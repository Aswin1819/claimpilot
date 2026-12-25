"""API flow, reviewer rules and the tamper-evident audit log."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from claimpilot.api import app
from claimpilot.store import AuditEvent, session_factory


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def created(client, case_by_id):
    c = case_by_id["case-022"]  # bariatric: BMI met, comorbidity met, prior treatment insufficient
    r = client.post(
        "/api/requests",
        json={"patient_id": c["patient_id"], "service": c["service"], "request_date": c["request_date"]},
    )
    assert r.status_code == 201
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
    assert len(client.get("/api/patients").json()) >= 30


def test_request_produces_cited_recommendation(created):
    assert created["recommendation"] == "needs_more_info"
    crit = {c["criterion_id"]: c for c in created["result"]["criteria"]}
    assert crit["bar.bmi"]["status"] == "met" and crit["bar.bmi"]["evidence"] and crit["bar.bmi"]["clauses"]


def test_unknown_patient_and_service(client):
    assert client.post("/api/requests", json={"patient_id": "nope", "service": "cpap"}).status_code == 404
    assert client.post("/api/requests", json={"patient_id": "x", "service": "nope"}).status_code == 422


def test_override_requires_reason(client, created):
    rid = created["id"]
    r = client.post(f"/api/requests/{rid}/decision", json={"reviewer": "rn.demo", "decision": "approve", "reason": ""})
    assert r.status_code == 422 and "reason" in r.json()["detail"]
    r = client.post(
        f"/api/requests/{rid}/decision",
        json={"reviewer": "rn.demo", "decision": "approve", "reason": "Weight program notes received by fax."},
    )
    assert r.status_code == 201 and r.json()["decisions"][-1]["overrides_ai"] is True


def test_agreeing_with_ai_needs_no_reason_but_deny_always_does(client, created):
    rid = created["id"]
    assert client.post(f"/api/requests/{rid}/decision", json={"reviewer": "rn", "decision": "pend"}).status_code == 201
    assert (
        client.post(
            f"/api/requests/{rid}/decision", json={"reviewer": "rn", "decision": "deny", "reason": "no"}
        ).status_code
        == 422
    )


def test_every_action_is_audited_and_chain_verifies(client, created):
    rid = created["id"]
    client.post(f"/api/requests/{rid}/decision", json={"reviewer": "rn", "decision": "pend"})
    client.get(f"/api/requests/{rid}")
    actions = [e["action"] for e in client.get(f"/api/audit?request_id={rid}").json()]
    for a in ("request.submitted", "recommendation.created", "reviewer.decision", "request.viewed"):
        assert a in actions
    assert client.get("/api/audit/verify").json()["valid"] is True


def test_tampering_breaks_the_chain(client, created):
    with session_factory()() as s:
        first = s.query(AuditEvent).order_by(AuditEvent.id).first()
        s.execute(update(AuditEvent).where(AuditEvent.id == first.id).values(actor="someone-else"))
        s.commit()
    v = client.get("/api/audit/verify").json()
    assert v["valid"] is False and v["broken_at_event_id"] == first.id


def test_path_traversal_patient_id_is_rejected(client):
    for bad in ("../../evals/cases", "..\\..\\x", "a/b"):
        r = client.post("/api/requests", json={"patient_id": bad, "service": "cpap"})
        assert r.status_code == 404


def test_blank_reviewer_and_second_final_decision_are_rejected(client, created):
    rid = created["id"]
    r = client.post(f"/api/requests/{rid}/decision", json={"reviewer": "   ", "decision": "pend"})
    assert r.status_code == 422
    ok = client.post(
        f"/api/requests/{rid}/decision",
        json={"reviewer": "rn", "decision": "deny", "reason": "BMI fine, but no prior program."},
    )
    assert ok.status_code == 201
    again = client.post(
        f"/api/requests/{rid}/decision",
        json={"reviewer": "rn", "decision": "approve", "reason": "changed my mind entirely"},
    )
    assert again.status_code == 409


def test_an_unexpected_review_failure_is_audited_not_lost(client, case_by_id, monkeypatch):
    from claimpilot import engine

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(engine, "review", boom)
    c = case_by_id["case-022"]
    r = client.post("/api/requests", json={"patient_id": c["patient_id"], "service": c["service"]})
    assert r.status_code == 500 and "disk on fire" not in r.text
    events = client.get("/api/audit?limit=5").json()
    assert events[0]["action"] == "review.failed" and events[1]["action"] == "request.submitted"
    assert events[0]["prev_hash"] == events[1]["hash"]  # appended to the chain, not forked


def test_audit_limit_is_validated(client):
    assert client.get("/api/audit?limit=-1").status_code == 422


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
