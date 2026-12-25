"""HTTP API (FastAPI). Run: uvicorn claimpilot.api:app --port 8103

Endpoints
  GET  /api/health
  GET  /api/services                      services + their criterion checklists
  GET  /api/patients                      synthetic patients available for intake
  GET  /api/patients/{id}/summary         key facts for the intake screen
  GET  /api/policies/{service}            the policy's chunked clauses
  POST /api/requests                      submit a prior-auth request -> runs the review
  GET  /api/requests                      work queue
  GET  /api/requests/{id}                 request + recommendation + reviewer decisions
  POST /api/requests/{id}/decision        reviewer approves / denies / pends (reason required to override)
  GET  /api/audit?request_id=             audit events
  GET  /api/audit/verify                  verify the audit hash chain
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import engine as review_engine
from .config import settings
from .criteria import SERVICES, criteria_for
from .fhir import list_patients, load_patient
from .llm import LLMError, get_judge
from .policies import load_policies
from .redaction import PHILeakError
from .retrieval import get_embedder
from .store import (
    AuditEvent,
    PriorAuthRequest,
    Recommendation,
    ReviewerDecision,
    audit,
    get_engine,
    init_db,
    session_factory,
    sync_policy_chunks,
    verify_audit_chain,
)

DECISION_TO_REC = {"approve": "likely_approve", "deny": "likely_deny", "pend": "needs_more_info"}


def _startup() -> None:
    init_db()
    clauses = review_engine.policy_index().clauses
    with session_factory()() as s:
        sync_policy_chunks(s, clauses, review_engine.policy_index().index.vectors, get_embedder().name)
        s.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _startup()
    yield


app = FastAPI(
    title="ClaimPilot API",
    version="0.1.0",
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


# --------------------------------------------------------------------------- schemas
class RequestIn(BaseModel):
    patient_id: str
    service: str
    request_date: date | None = None
    notes: str = Field(default="", max_length=2000)
    submitted_by: str = Field(default="intake-demo", max_length=128)


class DecisionIn(BaseModel):
    reviewer: str = Field(min_length=1, max_length=128)
    decision: Literal["approve", "deny", "pend"]
    reason: str = Field(default="", max_length=4000)

    @field_validator("reviewer", "reason", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v  # "   " is not a reviewer name


def request_out(s: Session, req: PriorAuthRequest) -> dict:
    rec = (
        s.execute(select(Recommendation).where(Recommendation.request_id == req.id).order_by(Recommendation.id.desc()))
        .scalars()
        .first()
    )
    decisions = (
        s.execute(select(ReviewerDecision).where(ReviewerDecision.request_id == req.id).order_by(ReviewerDecision.id))
        .scalars()
        .all()
    )
    try:
        patient_name = load_patient(req.patient_id).display_name
    except KeyError:
        patient_name = "(unknown)"
    return {
        "id": req.id,
        "patient_id": req.patient_id,
        "patient_name": patient_name,
        "service": req.service,
        "service_label": SERVICES.get(req.service, {}).get("label", req.service),
        "request_date": req.request_date.isoformat(),
        "notes": req.notes,
        "status": req.status,
        "submitted_by": req.submitted_by,
        "created_at": req.created_at.isoformat(),
        "recommendation": rec.recommendation if rec else None,
        "result": rec.result if rec else None,
        "decisions": [
            {
                "id": d.id,
                "reviewer": d.reviewer,
                "decision": d.decision,
                "overrides_ai": d.overrides_ai,
                "reason": d.reason,
                "created_at": d.created_at.isoformat(),
            }
            for d in decisions
        ],
    }


# --------------------------------------------------------------------------- routes
@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "judge": get_judge().name,
        "embedder": get_embedder().name,
        "database": get_engine().dialect.name,
        "dense_backend": review_engine.dense_backend(),
    }


@app.get("/api/services")
def services():
    return [
        {
            "service": k,
            **v,
            "criteria": [{"id": c.id, "title": c.title, "question": c.question} for c in criteria_for(k)],
        }
        for k, v in SERVICES.items()
    ]


@app.get("/api/patients")
def patients():
    return list_patients()


@app.get("/api/patients/{patient_id}/summary")
def patient_summary(patient_id: str):
    try:
        rec = load_patient(patient_id)
    except KeyError:
        raise HTTPException(404, "patient not found") from None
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


@app.get("/api/policies/{service}")
def policy(service: str):
    doc = load_policies().get(service)
    if not doc:
        raise HTTPException(404, "unknown service")
    return {
        "id": doc["document_display_id"],
        "title": doc["title"],
        "url": doc["source_url"],
        "clauses": [
            {"clause_id": c.clause_id, "label": c.label, "section": c.section, "text": c.text} for c in doc["clauses"]
        ],
    }


@app.post("/api/requests", status_code=201)
def create_request(body: RequestIn, s: DB):
    if body.service not in SERVICES:
        raise HTTPException(422, "unknown service")
    try:
        load_patient(body.patient_id)
    except KeyError:
        raise HTTPException(404, "patient not found") from None
    req = PriorAuthRequest(
        patient_id=body.patient_id,
        service=body.service,
        request_date=body.request_date or date.today(),
        notes=body.notes,
        submitted_by=body.submitted_by,
    )
    s.add(req)
    s.flush()
    audit(
        s,
        body.submitted_by,
        "request.submitted",
        req.id,
        {"service": req.service, "request_date": req.request_date.isoformat()},
    )
    # Commit before the review: model calls can take minutes, and no database transaction
    # (or audit-chain lock) may stay open that long.
    s.commit()

    def fail(action: str, status: int, message: str, error: str) -> HTTPException:
        req.status = "review_failed"
        audit(s, "system", action, req.id, {"error": error})
        s.commit()
        return HTTPException(status, message)

    try:
        result = review_engine.review(req.patient_id, req.service, req.request_date)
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
    audit(
        s,
        "claimpilot",
        "recommendation.created",
        req.id,
        {
            "recommendation": result["recommendation"],
            "judge": result["judge"],
            "criteria": {c["criterion_id"]: c["status"] for c in result["criteria"]},
            # what was sent to the model is recorded by hash only: provable, without storing prompts
            "prompt_sha256": {c["criterion_id"]: c["prompt_sha256"] for c in result["criteria"]},
        },
    )
    s.commit()
    return request_out(s, req)


@app.get("/api/requests")
def list_requests(s: DB):
    reqs = s.execute(select(PriorAuthRequest).order_by(PriorAuthRequest.id.desc())).scalars().all()
    out = []
    for r in reqs:
        d = request_out(s, r)
        d.pop("result")
        out.append(d)
    return out


@app.get("/api/requests/{request_id}")
def get_request(request_id: int, s: DB):
    req = s.get(PriorAuthRequest, request_id)
    if not req:
        raise HTTPException(404, "request not found")
    audit(s, "reviewer-ui", "request.viewed", req.id)  # PHI access is itself auditable
    s.commit()
    return request_out(s, req)


@app.post("/api/requests/{request_id}/decision", status_code=201)
def decide(request_id: int, body: DecisionIn, s: DB):
    req = s.get(PriorAuthRequest, request_id)
    if not req:
        raise HTTPException(404, "request not found")
    if req.status == "decided":
        raise HTTPException(409, "this request already has a final decision")
    rec = (
        s.execute(select(Recommendation).where(Recommendation.request_id == req.id).order_by(Recommendation.id.desc()))
        .scalars()
        .first()
    )
    overrides = rec is not None and DECISION_TO_REC[body.decision] != rec.recommendation
    if overrides and len(body.reason.strip()) < 10:
        raise HTTPException(422, "overriding the AI recommendation requires a reason (at least 10 characters)")
    if body.decision == "deny" and len(body.reason.strip()) < 10:
        raise HTTPException(422, "a denial requires a written reason (at least 10 characters)")
    d = ReviewerDecision(
        request_id=req.id,
        reviewer=body.reviewer,
        decision=body.decision,
        overrides_ai=overrides,
        reason=body.reason.strip(),
    )
    s.add(d)
    req.status = "pended" if body.decision == "pend" else "decided"
    audit(
        s,
        body.reviewer,
        "reviewer.override" if overrides else "reviewer.decision",
        req.id,
        {
            "decision": body.decision,
            "ai_recommendation": rec.recommendation if rec else None,
            "reason": body.reason.strip(),
        },
    )
    s.commit()
    return request_out(s, req)


@app.get("/api/audit")
def audit_log(s: DB, request_id: int | None = None, limit: Annotated[int, Query(ge=1, le=1000)] = 200):
    q = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)
    if request_id is not None:
        q = q.where(AuditEvent.request_id == request_id)
    return [
        {
            "id": e.id,
            "ts": e.ts.isoformat(),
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
def audit_verify(s: DB):
    return verify_audit_chain(s)
