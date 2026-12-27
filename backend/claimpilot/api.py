"""HTTP API (FastAPI). Run: uvicorn claimpilot.api:app --port 8103

Endpoints (all except health, services and policies need a signed-in user, see below)
  GET  /api/health
  GET  /api/me                            who the access token says you are
  GET  /api/services                      services, their criterion checklists and policy editions
  GET  /api/policies/{service}?on=        the clauses of the edition in force on a date (default today)
  POST /api/policies/reload               admin: read the policy files again (a payer published an edition)
  GET  /api/patients                      synthetic patients available for intake (access is audited)
  GET  /api/patients/{id}/summary         key facts for the intake screen (access is audited)
  POST /api/requests                      submit a prior-auth request -> runs the review
  GET  /api/requests                      work queue (open first, expedited first, then by due time)
  GET  /api/requests/{id}                 request + recommendation + reviewer decisions (access is audited)
  POST /api/requests/{id}/rereview        run the AI review again (policy changed, or the review failed)
  POST /api/requests/{id}/decision        reviewer approves / denies / pends
  GET  /api/audit?request_id=             audit events
  GET  /api/audit/verify?pinned_head=     verify the audit hash chain

Sign-in and roles. Every call that touches patient data carries an OIDC access token
(`Authorization: Bearer ...`); auth.py checks its signature, issuer, audience and expiry and reads
the user and role from it, and from nothing else. The roles follow how a utilization-management
team works:
    intake      submits requests; cannot decide them
    nurse       approves or pends; cannot deny (a denial is a medical judgement)
    physician   medical director: approves, pends or denies
    compliance  reads everything, including the full audit log; changes nothing
    admin       loads new policy editions; sees no patient data
Nobody decides a request they submitted themselves.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import engine as review_engine
from .auth import User, current_user
from .config import settings
from .criteria import CHECKLIST_WRITTEN_FOR, SERVICES, criteria_for
from .fhir import list_patients, load_patient
from .llm import LLMError, get_judge
from .policies import (
    edition_for_review,
    edition_on,
    editions_summary,
    load_policies,
    policy_version,
    reload_policies,
    version_of,
)
from .redaction import PHILeakError, RedactionContext
from .retrieval import get_embedder
from .store import (
    AuditEvent,
    PriorAuthRequest,
    Recommendation,
    ReviewerDecision,
    audit,
    get_engine,
    hold_write_lock,
    init_db,
    session_factory,
    sync_policy_chunks,
    utcnow,
    verify_audit_chain,
)

DECISION_TO_REC = {"approve": "likely_approve", "deny": "likely_deny", "pend": "needs_more_info"}
OPEN_STATUSES = ("pending_review", "pended")
# CMS-0057-F (in force from 2026): decide expedited requests within 72 hours, standard within 7 days.
TURNAROUND = {"expedited": timedelta(hours=72), "standard": timedelta(days=7)}
MIN_REASON = 10
MAX_SERVICE_AHEAD_DAYS = 365


def _sync_chunks(s: Session) -> dict:
    index = review_engine.policy_index()
    return sync_policy_chunks(s, index.clauses, index.index.vectors, get_embedder().name)


def _startup() -> None:
    init_db()
    with session_factory()() as s:
        out = _sync_chunks(s)
        s.commit()
    if out["removed"]:
        log.info("policy chunks: removed %d clause(s) no policy edition contains any more", out["removed"])


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _startup()
    yield


app = FastAPI(
    title="ClaimPilot API",
    version="0.2.0",
    lifespan=lifespan,
    description="Prior-authorization review copilot. DEMO ONLY - synthetic data, not for clinical use.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)


log = logging.getLogger(__name__)


def db() -> Iterator[Session]:
    s = session_factory()()
    try:
        yield s
    finally:
        s.close()


DB = Annotated[Session, Depends(db)]


# --------------------------------------------------------------------------- roles (who is asking: auth.py)
def require(*roles: str):
    def check(user: Annotated[User, Depends(current_user)]) -> User:
        if user.role not in roles:
            raise HTTPException(403, f"the {user.role} role cannot do this (allowed: {', '.join(roles)})")
        return user

    return check


AnyUser = Annotated[User, Depends(current_user)]
# Patient data is for the care team and compliance; the administrator runs the system without it.
Staff = Annotated[User, Depends(require("intake", "nurse", "physician", "compliance"))]
Submitter = Annotated[User, Depends(require("intake", "nurse", "physician"))]
Reviewer = Annotated[User, Depends(require("nurse", "physician"))]
AuditReader = Annotated[User, Depends(require("nurse", "physician", "compliance"))]
Compliance = Annotated[User, Depends(require("compliance"))]
Admin = Annotated[User, Depends(require("admin"))]


# --------------------------------------------------------------------------- schemas
class RequestIn(BaseModel):
    patient_id: str
    service: str
    request_date: date | None = None
    # planned date of service; picks the policy edition in force. Default: the request date.
    service_date: date | None = None
    notes: str = Field(default="", max_length=2000)
    priority: Literal["standard", "expedited"] = "standard"
    expedite_reason: str = Field(default="", max_length=1000)
    resubmission_of: int | None = None


class DecisionIn(BaseModel):
    decision: Literal["approve", "deny", "pend"]
    reason: str = Field(default="", max_length=4000)
    # Older clients sent the reviewer's name here. The signed-in user is the reviewer; any other
    # name is refused rather than silently recorded.
    reviewer: str | None = Field(default=None, max_length=128)

    @field_validator("reviewer", "reason", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


# --------------------------------------------------------------------------- read helpers
def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite drops tzinfo


def _latest_rec(s: Session, request_id: int) -> Recommendation | None:
    return (
        s.execute(
            select(Recommendation).where(Recommendation.request_id == request_id).order_by(Recommendation.id.desc())
        )
        .scalars()
        .first()
    )


def _decisions(s: Session, request_id: int) -> list[ReviewerDecision]:
    return list(
        s.execute(
            select(ReviewerDecision).where(ReviewerDecision.request_id == request_id).order_by(ReviewerDecision.id)
        )
        .scalars()
        .all()
    )


def _service_date(req: PriorAuthRequest) -> date:
    return req.service_date or req.request_date


def _policy_status(rec: Recommendation | None, req: PriorAuthRequest) -> dict | None:
    """Was the AI review done on the policy edition that applies to this request?

    The edition that applies is the one in force on the date of service, not today's. `changed`
    means it differs from the one the review used (the payer edited it, or published an edition
    that takes effect on or before the date of service). `newer_edition` names an edition that
    takes effect after the date of service: it does not apply here, but reviewers should know."""
    service = req.service
    if rec is None or service not in load_policies():
        return None
    used = {k: (rec.result.get("policy") or {}).get(k) for k in ("version", "effective_date", "content_sha256")}
    doc, in_force = edition_for_review(service, _service_date(req))
    applies = version_of(doc)
    latest = editions_summary(service)[-1]
    written_for = CHECKLIST_WRITTEN_FOR.get(service, {})
    return {
        "reviewed_with": used,
        "current": applies,  # the edition that applies: in force on the date of service
        "service_date": _service_date(req).isoformat(),
        # False: the date of service is older than every edition on file; the earliest one applies
        "in_force_on_service_date": in_force,
        "changed": used["content_sha256"] != applies["content_sha256"],
        "newer_edition": latest if latest["content_sha256"] != applies["content_sha256"] else None,
        # the criterion checklist was written from another edition of the policy
        "checklist_written_for": written_for,
        "checklist_outdated": written_for.get("content_sha256") != applies["content_sha256"],
    }


def request_out(s: Session, req: PriorAuthRequest, detail: bool = True) -> dict:
    rec = _latest_rec(s, req.id)
    decisions = _decisions(s, req.id)
    try:
        patient_name = load_patient(req.patient_id).display_name
    except KeyError:
        patient_name = "(unknown)"
    due = _aware(req.due_at)
    out = {
        "id": req.id,
        "patient_id": req.patient_id,
        "patient_name": patient_name,
        "service": req.service,
        "service_label": SERVICES.get(req.service, {}).get("label", req.service),
        "request_date": req.request_date.isoformat(),
        "service_date": _service_date(req).isoformat(),
        "notes": req.notes,
        "status": req.status,
        "submitted_by": req.submitted_by,
        "created_at": _aware(req.created_at).isoformat(),
        "priority": req.priority or "standard",
        "expedite_reason": req.expedite_reason or "",
        "due_at": due.isoformat() if due else None,
        "overdue": bool(due and req.status in OPEN_STATUSES and utcnow() > due),
        "resubmission_of": req.resubmission_of,
        "recommendation": rec.recommendation if rec else None,
        "policy_status": _policy_status(rec, req),
        "decisions": [
            {
                "id": d.id,
                "reviewer": d.reviewer,
                "decision": d.decision,
                "overrides_ai": d.overrides_ai,
                "reason": d.reason,
                "created_at": _aware(d.created_at).isoformat(),
            }
            for d in decisions
        ],
    }
    if detail:
        out["result"] = rec.result if rec else None
        out["reviews"] = [
            {
                "id": r.id,
                "recommendation": r.recommendation,
                "judge": r.judge,
                "policy_version": (r.result.get("policy") or {}).get("version"),
                "policy_sha256": (r.result.get("policy") or {}).get("content_sha256"),
                "created_at": _aware(r.created_at).isoformat(),
            }
            for r in s.execute(
                select(Recommendation).where(Recommendation.request_id == req.id).order_by(Recommendation.id)
            ).scalars()
        ]
        out["previous_request"] = _previous(s, req.resubmission_of)
    return out


def _previous(s: Session, request_id: int | None) -> dict | None:
    if request_id is None:
        return None
    prev = s.get(PriorAuthRequest, request_id)
    if prev is None:
        return None
    final = next((d for d in reversed(_decisions(s, prev.id)) if d.decision != "pend"), None)
    return {
        "id": prev.id,
        "status": prev.status,
        "decision": final.decision if final else None,
        "reason": final.reason if final else "",
        "reviewer": final.reviewer if final else None,
        "decided_at": _aware(final.created_at).isoformat() if final else None,
    }


# --------------------------------------------------------------------------- routes: reference data
@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "judge": get_judge().name,
        "embedder": get_embedder().name,
        "database": get_engine().dialect.name,
        "dense_backend": review_engine.dense_backend(),
    }


@app.get("/api/me")
def me(user: AnyUser):
    return {"id": user.id, "name": user.name, "role": user.role}


@app.get("/api/services")
def services():
    return [
        {
            "service": k,
            **v,
            "criteria": [{"id": c.id, "title": c.title, "question": c.question} for c in criteria_for(k)],
            "policy_version": policy_version(k),
            "editions": editions_summary(k),
        }
        for k, v in SERVICES.items()
    ]


@app.get("/api/policies/{service}")
def policy(service: str, on: date | None = None):
    if service not in load_policies():
        raise HTTPException(404, "unknown service")
    doc = load_policies()[service] if on is None else edition_on(service, on)
    if doc is None:
        raise HTTPException(404, f"no edition of this policy was in force on {on}")
    return {
        "id": doc["document_display_id"],
        "title": doc["title"],
        "url": doc["source_url"],
        **version_of(doc),
        "clauses": [
            {"clause_id": c.clause_id, "label": c.label, "section": c.section, "text": c.text} for c in doc["clauses"]
        ],
    }


@app.post("/api/policies/reload")
def policies_reload(user: Admin, s: DB):
    """Read the policy files again after a payer publishes an edition (no restart needed), and make
    the policy_chunks table match: new clauses are added, clauses no edition contains are deleted."""
    reload_policies()
    try:
        out = _sync_chunks(s)
    except ValueError as e:  # two files claim the same version with different text
        s.rollback()
        raise HTTPException(422, str(e)) from e
    editions = {k: [e["version"] for e in editions_summary(k)] for k in load_policies()}
    audit(
        s,
        user.id,
        "policy.reloaded",
        None,
        {
            "role": user.role,
            "editions": editions,
            "chunks_added": out["written"],
            "chunks_removed": out["removed_keys"],
        },
    )
    s.commit()
    return {"editions": editions, "chunks_added": out["written"], "chunks_removed": out["removed"]}


@app.get("/api/patients")
def patients(user: Staff, s: DB):
    rows = list_patients()
    # Opening the list shows every patient's name and age: that is a PHI access too (D20).
    audit(s, user.id, "patient.list_viewed", None, {"role": user.role, "patients_shown": len(rows)})
    s.commit()
    return rows


@app.get("/api/patients/{patient_id}/summary")
def patient_summary(patient_id: str, user: Staff, s: DB):
    try:
        rec = load_patient(patient_id)
    except KeyError:
        raise HTTPException(404, "patient not found") from None
    audit(s, user.id, "patient.summary_viewed", None, {"role": user.role, "patient_id": patient_id})
    s.commit()
    conds = sorted({f.text for f in rec.facts if f.kind == "condition" and "resolved" not in f.text})
    latest: dict[str, tuple] = {}
    for f in rec.facts:
        if f.kind == "observation" and f.when:
            name = f.text.split(":")[0]
            if name not in latest or f.when > latest[name][0]:
                latest[name] = (f.when, f.text)
    wanted = (
        "Body mass index (BMI) [Ratio]",
        "Tobacco smoking status",
        "Oxygen saturation in Arterial blood",
        "Body Weight",
    )
    return {
        "patient_id": rec.patient_id,
        "name": rec.display_name,
        "birth_date": rec.patient.get("birthDate"),
        "gender": rec.patient.get("gender"),
        "active_conditions": conds[:40],
        "key_observations": [{"date": latest[n][0].isoformat(), "text": latest[n][1]} for n in wanted if n in latest],
    }


# --------------------------------------------------------------------------- routes: requests
def _run_review(s: Session, req: PriorAuthRequest, action: str, extra: dict | None = None) -> None:
    """Run the AI review for a request that is already committed, and record the outcome.
    Failures are recorded on the request and in the audit log before the HTTP error goes out."""

    def fail(audit_action: str, status: int, message: str, error: str) -> HTTPException:
        req.status = "review_failed"
        audit(s, "system", audit_action, req.id, {"error": error})
        s.commit()
        return HTTPException(status, message)

    try:
        result = review_engine.review(req.patient_id, req.service, req.request_date, service_date=req.service_date)
    except PHILeakError as e:
        raise fail(
            "llm.blocked_phi", 500, "review blocked by the PHI guard; nothing was sent to the model", str(e)
        ) from e
    except LLMError as e:
        raise fail("llm.error", 502, f"the model could not be reached: {e}", str(e)) from e
    except Exception as e:  # noqa: BLE001 - any other failure must still be recorded, not lost
        log.exception("review failed for request %s", req.id)
        raise fail(
            "review.failed", 500, "the review failed with an internal error; see the server log", type(e).__name__
        ) from e
    s.add(
        Recommendation(request_id=req.id, recommendation=result["recommendation"], judge=result["judge"], result=result)
    )
    if req.status == "review_failed":
        req.status = "pending_review"
    audit(
        s,
        "claimpilot",
        action,
        req.id,
        {
            "recommendation": result["recommendation"],
            "judge": result["judge"],
            "policy_version": result["policy"]["version"],
            "policy_sha256": result["policy"]["content_sha256"],
            "criteria": {c["criterion_id"]: c["status"] for c in result["criteria"]},
            # what was sent to the model is recorded by hash only: provable, without storing prompts
            "prompt_sha256": {c["criterion_id"]: c["prompt_sha256"] for c in result["criteria"]},
            **(extra or {}),
        },
    )
    s.commit()


@app.post("/api/requests", status_code=201)
def create_request(body: RequestIn, user: Submitter, s: DB):
    if body.service not in SERVICES:
        raise HTTPException(
            422,
            f"ClaimPilot has no coverage policy for '{body.service}'. Supported: {', '.join(SERVICES)}. "
            "Route this request to the manual review queue.",
        )
    try:
        record = load_patient(body.patient_id)
    except KeyError:
        raise HTTPException(404, "patient not found") from None
    request_date = body.request_date or date.today()
    if request_date > date.today():
        raise HTTPException(422, "the request date cannot be in the future")
    service_date = body.service_date or request_date
    if service_date > request_date + timedelta(days=MAX_SERVICE_AHEAD_DAYS):
        raise HTTPException(422, "the date of service is more than a year after the request date")
    edition, _in_force = edition_for_review(body.service, service_date)
    scrubber = RedactionContext.for_patient(record, request_date)
    notes, expedite_reason = scrubber.scrub_identifiers(body.notes), scrubber.scrub_identifiers(body.expedite_reason)
    if body.priority == "expedited" and len(body.expedite_reason.strip()) < MIN_REASON:
        raise HTTPException(
            422, "an expedited request needs a reason (at least 10 characters): why would waiting harm the patient?"
        )

    hold_write_lock(s)  # the duplicate check and the insert must not interleave with another submit
    if body.resubmission_of is not None:
        prev = s.get(PriorAuthRequest, body.resubmission_of)
        last = _previous(s, body.resubmission_of)
        if (
            prev is None
            or prev.patient_id != body.patient_id
            or prev.service != body.service
            or not last
            or last["decision"] != "deny"
        ):
            raise HTTPException(422, "resubmission_of must name a denied request for the same patient and service")
    open_dup = (
        s.execute(
            select(PriorAuthRequest).where(
                PriorAuthRequest.patient_id == body.patient_id,
                PriorAuthRequest.service == body.service,
                PriorAuthRequest.status.in_(OPEN_STATUSES),
            )
        )
        .scalars()
        .first()
    )
    if open_dup:
        raise HTTPException(
            409,
            f"request #{open_dup.id} for this patient and service is still open. "
            "Add the new documents to it instead of submitting again.",
        )

    now = utcnow()
    req = PriorAuthRequest(
        patient_id=body.patient_id,
        service=body.service,
        request_date=request_date,
        service_date=service_date,
        notes=notes,
        submitted_by=user.id,
        priority=body.priority,
        expedite_reason=expedite_reason.strip(),
        created_at=now,
        due_at=now + TURNAROUND[body.priority],
        resubmission_of=body.resubmission_of,
    )
    s.add(req)
    s.flush()
    audit(
        s,
        user.id,
        "request.submitted",
        req.id,
        {
            "role": user.role,
            "service": req.service,
            "request_date": req.request_date.isoformat(),
            "service_date": service_date.isoformat(),
            "policy_version": str(edition.get("document_version", "")),
            **({} if _in_force else {"service_date_older_than_every_edition": True}),
            "priority": req.priority,
            **({"resubmission_of": req.resubmission_of} if req.resubmission_of else {}),
        },
    )
    # Commit before the review: model calls can take minutes, and no database transaction
    # (or audit-chain lock) may stay open that long.
    s.commit()
    _run_review(s, req, "recommendation.created")
    out = request_out(s, req)
    out["identifiers_removed"] = notes != body.notes or expedite_reason != body.expedite_reason
    return out


def _queue_key(r: PriorAuthRequest):
    is_open = r.status in OPEN_STATUSES or r.status == "review_failed"
    due = _aware(r.due_at) or datetime.max.replace(tzinfo=UTC)
    # open work first; within it, expedited first, then the soonest deadline; closed work newest first
    return (0, r.priority != "expedited", due, 0) if is_open else (1, False, datetime.max.replace(tzinfo=UTC), -r.id)


@app.get("/api/requests")
def list_requests(_user: Staff, s: DB):
    reqs = s.execute(select(PriorAuthRequest)).scalars().all()
    return [request_out(s, r, detail=False) for r in sorted(reqs, key=_queue_key)]


@app.get("/api/requests/{request_id}")
def get_request(request_id: int, user: Staff, s: DB):
    req = s.get(PriorAuthRequest, request_id)
    if not req:
        raise HTTPException(404, "request not found")
    audit(s, user.id, "request.viewed", req.id, {"role": user.role})  # PHI access is itself auditable
    s.commit()
    return request_out(s, req)


@app.post("/api/requests/{request_id}/rereview")
def rereview(request_id: int, user: Reviewer, s: DB):
    """Run the review again on the policy in force now. Earlier recommendations are kept."""
    req = s.get(PriorAuthRequest, request_id)
    if not req:
        raise HTTPException(404, "request not found")
    if req.status == "decided":
        raise HTTPException(409, "this request already has a final decision")
    old = _latest_rec(s, req.id)
    audit(s, user.id, "review.rerun_requested", req.id, {"role": user.role})
    s.commit()
    _run_review(
        s,
        req,
        "recommendation.rerun",
        {
            "previous_recommendation": old.recommendation if old else None,
            "previous_policy_version": (old.result.get("policy") or {}).get("version") if old else None,
        },
    )
    return request_out(s, req)


@app.post("/api/requests/{request_id}/decision", status_code=201)
def decide(request_id: int, body: DecisionIn, user: Reviewer, s: DB):
    req = s.get(PriorAuthRequest, request_id)
    if not req:
        raise HTTPException(404, "request not found")
    if body.reviewer and body.reviewer != user.id:
        raise HTTPException(422, "the reviewer is the signed-in user; a decision cannot be recorded for someone else")
    if req.status == "decided":
        raise HTTPException(409, "this request already has a final decision")
    if req.submitted_by == user.id:
        raise HTTPException(403, "you submitted this request; another reviewer must decide it")
    if body.decision == "deny" and user.role != "physician":
        raise HTTPException(
            403, "only a physician reviewer can deny a request. Pend it and send it to the medical director."
        )
    # Reviewers write reasons in their own words; a patient's name, record number or phone number
    # must not land in the decision record or the audit log (which compliance exports). The same
    # identifier scrubber as the model's door runs here, and the reviewer is told what was removed.
    try:
        reason = RedactionContext.for_patient(load_patient(req.patient_id), req.request_date).scrub_identifiers(
            body.reason
        )
    except KeyError:
        reason = body.reason
    rec = _latest_rec(s, req.id)
    overrides = rec is not None and DECISION_TO_REC[body.decision] != rec.recommendation
    # placeholders the scrubber left are not reasoning: "[phone removed]" alone is no reason
    words = re.sub(r"\[[^\]]* removed\]", "", reason).strip()
    if overrides and len(words) < MIN_REASON:
        raise HTTPException(422, "overriding the AI recommendation requires a reason (at least 10 characters)")
    if body.decision == "deny" and len(words) < MIN_REASON:
        raise HTTPException(422, "a denial requires a written reason (at least 10 characters)")
    d = ReviewerDecision(
        request_id=req.id,
        reviewer=user.id,
        decision=body.decision,
        overrides_ai=overrides,
        reason=reason,
    )
    s.add(d)
    req.status = "pended" if body.decision == "pend" else "decided"
    ps = _policy_status(rec, req)
    audit(
        s,
        user.id,
        "reviewer.override" if overrides else "reviewer.decision",
        req.id,
        {
            "role": user.role,
            "decision": body.decision,
            "ai_recommendation": rec.recommendation if rec else None,
            "reason": reason,
            **({"identifiers_removed_from_reason": True} if reason != body.reason else {}),
            **({"policy_changed_since_review": True} if ps and ps["changed"] else {}),
        },
    )
    s.commit()
    out = request_out(s, req)
    out["identifiers_removed"] = reason != body.reason
    return out


# --------------------------------------------------------------------------- routes: audit
@app.get("/api/audit")
def audit_log(
    user: AuditReader, s: DB, request_id: int | None = None, limit: Annotated[int, Query(ge=1, le=1000)] = 200
):
    if request_id is None and user.role != "compliance":
        raise HTTPException(403, "only compliance can read the full audit log; reviewers can read one request's trail")
    q = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)
    if request_id is not None:
        q = q.where(AuditEvent.request_id == request_id)
    return [
        {
            "id": e.id,
            "ts": _aware(e.ts).isoformat(),
            "actor": e.actor,
            "action": e.action,
            "request_id": e.request_id,
            "details": e.details,
            "hash": e.hash,
            "prev_hash": e.prev_hash,
        }
        for e in s.execute(q).scalars()
    ]


@app.get("/api/audit/verify")
def audit_verify(_user: Compliance, s: DB, pinned_head: Annotated[str | None, Query(max_length=64)] = None):
    return verify_audit_chain(s, pinned_head)
