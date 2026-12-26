"""API flow, reviewer rules and the tamper-evident audit log."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from claimpilot.api import app
from claimpilot.store import AuditEvent, PriorAuthRequest, session_factory


def who(role: str, name: str | None = None) -> dict:
    """Demo identity headers (the API's stand-in for single sign-on)."""
    return {"X-ClaimPilot-User": name or f"{role}.demo", "X-ClaimPilot-Role": role}


INTAKE, NURSE, MD, COMPLIANCE = who("intake"), who("nurse"), who("physician"), who("compliance")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def close_open_requests():
    """Each test starts with no open request, so the duplicate rule does not leak between tests."""
    with session_factory()() as s:
        s.execute(
            update(PriorAuthRequest)
            .where(PriorAuthRequest.status.in_(("pending_review", "pended")))
            .values(status="decided")
        )
        s.commit()


@pytest.fixture
def created(client, case_by_id):
    close_open_requests()
    c = case_by_id["case-022"]  # bariatric: BMI met, comorbidity met, prior treatment insufficient
    r = client.post(
        "/api/requests",
        json={"patient_id": c["patient_id"], "service": c["service"], "request_date": c["request_date"]},
        headers=INTAKE,
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_health_reports_offline_components(client):
    h = client.get("/api/health").json()
    assert h["judge"].startswith("fake") and h["database"] == "sqlite"


def test_services_and_patients(client):
    assert {s["service"] for s in client.get("/api/services").json()} == {
        "cpap",
        "home_oxygen",
        "bariatric_surgery",
        "ldct_lung_screening",
    }
    assert len(client.get("/api/patients", headers=INTAKE).json()) >= 30


def test_request_produces_cited_recommendation(created):
    assert created["recommendation"] == "needs_more_info"
    crit = {c["criterion_id"]: c for c in created["result"]["criteria"]}
    assert crit["bar.bmi"]["status"] == "met" and crit["bar.bmi"]["evidence"] and crit["bar.bmi"]["clauses"]
    assert created["submitted_by"] == "intake.demo" and created["priority"] == "standard"
    assert created["policy_status"]["changed"] is False


def test_unknown_patient_and_service(client):
    assert (
        client.post("/api/requests", json={"patient_id": "nope", "service": "cpap"}, headers=INTAKE).status_code == 404
    )
    r = client.post("/api/requests", json={"patient_id": "x", "service": "mri_lumbar_spine"}, headers=INTAKE)
    assert r.status_code == 422 and "manual review" in r.json()["detail"]


def test_override_requires_reason(client, created):
    rid = created["id"]
    r = client.post(f"/api/requests/{rid}/decision", json={"decision": "approve", "reason": ""}, headers=NURSE)
    assert r.status_code == 422 and "reason" in r.json()["detail"]
    r = client.post(
        f"/api/requests/{rid}/decision",
        json={"decision": "approve", "reason": "Weight program notes received by fax."},
        headers=NURSE,
    )
    assert r.status_code == 201 and r.json()["decisions"][-1]["overrides_ai"] is True
    assert r.json()["decisions"][-1]["reviewer"] == "nurse.demo"


def test_agreeing_with_ai_needs_no_reason_but_deny_always_does(client, created):
    rid = created["id"]
    assert client.post(f"/api/requests/{rid}/decision", json={"decision": "pend"}, headers=NURSE).status_code == 201
    r = client.post(f"/api/requests/{rid}/decision", json={"decision": "deny", "reason": "no"}, headers=MD)
    assert r.status_code == 422


def test_every_action_is_audited_and_chain_verifies(client, created):
    rid = created["id"]
    client.post(f"/api/requests/{rid}/decision", json={"decision": "pend"}, headers=NURSE)
    client.get(f"/api/requests/{rid}", headers=MD)
    events = client.get(f"/api/audit?request_id={rid}", headers=COMPLIANCE).json()
    actions = [e["action"] for e in events]
    for a in ("request.submitted", "recommendation.created", "reviewer.decision", "request.viewed"):
        assert a in actions
    viewed = next(e for e in events if e["action"] == "request.viewed")
    assert viewed["actor"] == "physician.demo" and viewed["details"]["role"] == "physician"  # who saw what
    assert client.get("/api/audit/verify", headers=COMPLIANCE).json()["valid"] is True


def test_tampering_breaks_the_chain(client, created):
    with session_factory()() as s:
        first = s.query(AuditEvent).order_by(AuditEvent.id).first()
        original = first.actor
        s.execute(update(AuditEvent).where(AuditEvent.id == first.id).values(actor="someone-else"))
        s.commit()
    v = client.get("/api/audit/verify", headers=COMPLIANCE).json()
    assert v["valid"] is False and v["broken_at_event_id"] == first.id
    with session_factory()() as s:  # put it back so later tests see a valid chain
        s.execute(update(AuditEvent).where(AuditEvent.id == first.id).values(actor=original))
        s.commit()


def test_cutting_off_the_newest_events_is_caught_by_a_pinned_head(client, created):
    head = client.get("/api/audit/verify", headers=COMPLIANCE).json()["head_hash"]
    with session_factory()() as s:
        last = s.query(AuditEvent).order_by(AuditEvent.id.desc()).first()
        s.delete(last)
        s.commit()
    plain = client.get("/api/audit/verify", headers=COMPLIANCE).json()
    assert plain["valid"] is True  # a shorter chain is still a valid chain...
    pinned = client.get(f"/api/audit/verify?pinned_head={head}", headers=COMPLIANCE).json()
    assert pinned["valid"] is False and "pinned head" in pinned["problem"]  # ...the pinned head is what catches it


def test_path_traversal_patient_id_is_rejected(client):
    for bad in ("../../evals/cases", "..\\..\\x", "a/b"):
        r = client.post("/api/requests", json={"patient_id": bad, "service": "cpap"}, headers=INTAKE)
        assert r.status_code == 404


def test_reviewer_must_be_the_signed_in_user_and_second_final_decision_is_rejected(client, created):
    rid = created["id"]
    r = client.post(
        f"/api/requests/{rid}/decision", json={"reviewer": "someone else", "decision": "pend"}, headers=NURSE
    )
    assert r.status_code == 422
    ok = client.post(
        f"/api/requests/{rid}/decision",
        json={"decision": "deny", "reason": "BMI fine, but no prior program."},
        headers=MD,
    )
    assert ok.status_code == 201
    again = client.post(
        f"/api/requests/{rid}/decision", json={"decision": "approve", "reason": "changed my mind entirely"}, headers=MD
    )
    assert again.status_code == 409


def test_an_unexpected_review_failure_is_audited_not_lost(client, case_by_id, monkeypatch):
    from claimpilot import engine

    close_open_requests()

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(engine, "review", boom)
    c = case_by_id["case-022"]
    r = client.post("/api/requests", json={"patient_id": c["patient_id"], "service": c["service"]}, headers=INTAKE)
    assert r.status_code == 500 and "disk on fire" not in r.text
    events = client.get("/api/audit?limit=5", headers=COMPLIANCE).json()
    assert events[0]["action"] == "review.failed" and events[1]["action"] == "request.submitted"
    assert events[0]["prev_hash"] == events[1]["hash"]  # appended to the chain, not forked


def test_audit_limit_is_validated(client):
    assert client.get("/api/audit?limit=-1", headers=COMPLIANCE).status_code == 422


def test_concurrent_audit_writers_do_not_fork_the_chain(client):
    from concurrent.futures import ThreadPoolExecutor

    from claimpilot.store import audit

    def write(i):
        with session_factory()() as s:
            audit(s, "load-test", "test.concurrent", None, {"i": i})
            s.commit()

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(24)))
    with session_factory()() as s:
        evs = s.query(AuditEvent).order_by(AuditEvent.id).all()
    tail = evs[-24:]
    assert all(e.action == "test.concurrent" for e in tail)
    assert all(b.prev_hash == a.hash for a, b in zip(evs[-25:-1], tail, strict=True))
    assert len({e.prev_hash for e in evs}) == len(evs)  # no two events share a parent
