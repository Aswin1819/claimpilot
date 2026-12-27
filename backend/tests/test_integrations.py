"""Regression tests for the deferred edge cases closed after the scenario pass (docs/edge-cases.md):

- real sign-in: OIDC access tokens, checked against the identity provider's keys (D22)
- patient identifiers in reviewer decision reasons and intake notes (D23)
- opening the patient list is audited (D20)
- every policy edition is kept; the one in force on the date of service applies (D24, D25)
- policy chunks no edition contains are deleted from the table (D26)

Offline like the rest: tokens are signed with a throwaway key (tokens.py).
"""

import html
import json
import re
import shutil
import time
from datetime import date, timedelta
from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from tokens import OTHER_KEY, REALM_ROLE, bearer, token, who

from claimpilot import fhir, policies
from claimpilot.api import app
from claimpilot.config import settings
from claimpilot.store import PolicyChunk, PriorAuthRequest, session_factory

INTAKE, NURSE, MD, COMPLIANCE, ADMIN = (who(r) for r in ("intake", "nurse", "physician", "compliance", "admin"))


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_open_requests(client):
    with session_factory()() as s:
        s.execute(
            update(PriorAuthRequest)
            .where(PriorAuthRequest.status.in_(("pending_review", "pended")))
            .values(status="decided")
        )
        s.commit()


def submit(client, case, headers=INTAKE, **extra):
    body = {"patient_id": case["patient_id"], "service": case["service"], "request_date": case["request_date"], **extra}
    return client.post("/api/requests", json=body, headers=headers)


def audit_events(client, **query):
    q = "&".join(f"{k}={v}" for k, v in query.items())
    return client.get(f"/api/audit?{q}", headers=COMPLIANCE).json()


# --------------------------------------------------------------------------- sign-in (D22)
def test_identity_headers_no_longer_sign_anyone_in(client):
    forged = {"X-ClaimPilot-User": "Dr. A. Okafor", "X-ClaimPilot-Role": "physician"}
    r = client.get("/api/requests", headers=forged)
    assert r.status_code == 401 and "sign in" in r.json()["detail"]


@pytest.mark.parametrize(
    ("label", "make"),
    [
        ("signed with another key", lambda: token("rivera", ["nurse_reviewer"], key=OTHER_KEY)),
        ("expired", lambda: token("rivera", ["nurse_reviewer"], exp=int(time.time()) - 120)),
        ("another issuer", lambda: token("rivera", ["nurse_reviewer"], iss="https://idp.example.test/realms/other")),
        ("another audience", lambda: token("rivera", ["nurse_reviewer"], aud="some-other-api")),
        (
            "no signature (alg none)",
            lambda: jwt.encode(
                {"iss": settings.oidc_issuer, "aud": settings.oidc_audience, "sub": "x", "iat": 1, "exp": 2**31},
                None,
                "none",
            ),
        ),
        ("not a token", lambda: "hello"),
    ],
)
def test_a_token_that_fails_any_check_is_refused(client, label, make):
    r = client.get("/api/requests", headers=bearer(make()))
    assert r.status_code == 401, label


def test_an_expired_token_says_sign_in_again(client):
    r = client.get("/api/me", headers=bearer(token("rivera", ["nurse_reviewer"], exp=int(time.time()) - 120)))
    assert r.status_code == 401 and "expired" in r.json()["detail"]


def test_the_user_and_role_come_from_the_token(client):
    tok = token("rivera", ["nurse_reviewer"], name="J. Rivera, RN")
    me = client.get("/api/me", headers=bearer(tok)).json()
    assert me == {"id": "rivera", "name": "J. Rivera, RN", "role": "nurse"}
    # headers sent next to the token change nothing
    extra = {**who("nurse", "rivera"), "X-ClaimPilot-User": "okafor", "X-ClaimPilot-Role": "physician"}
    assert client.get("/api/me", headers=extra).json()["role"] == "nurse"


def test_an_account_needs_exactly_one_claimpilot_role(client):
    none = client.get("/api/me", headers=bearer(token("guest", [])))
    assert none.status_code == 403 and "no ClaimPilot role" in none.json()["detail"]
    two = client.get("/api/me", headers=bearer(token("both", ["medical_director", "compliance"])))
    assert two.status_code == 403 and "exactly one" in two.json()["detail"]


def test_the_admin_runs_the_system_but_sees_no_patient_data(client):
    for path in ("/api/patients", "/api/requests", "/api/audit", "/api/audit/verify"):
        assert client.get(path, headers=ADMIN).status_code == 403, path
    for role in ("intake", "nurse", "physician", "compliance"):
        assert client.post("/api/policies/reload", headers=who(role)).status_code == 403, role
    r = client.post("/api/policies/reload", headers=ADMIN)
    assert r.status_code == 200 and set(r.json()["editions"]) >= {"cpap", "home_oxygen"}
    assert audit_events(client, limit=1)[0]["action"] == "policy.reloaded"


def test_decisions_and_audit_record_the_signed_in_username(client, case_by_id):
    rid = submit(client, case_by_id["case-002"], headers=who("intake", "maya")).json()["id"]
    d = client.post(f"/api/requests/{rid}/decision", json={"decision": "pend"}, headers=who("nurse", "rivera"))
    assert d.status_code == 201 and d.json()["decisions"][-1]["reviewer"] == "rivera"
    actors = {e["action"]: e["actor"] for e in audit_events(client, request_id=rid)}
    assert actors["request.submitted"] == "maya" and actors["reviewer.decision"] == "rivera"


def test_realm_export_matches_the_roles_the_api_knows():
    realm_file = Path(__file__).resolve().parents[2] / "deploy" / "keycloak" / "realm-claimpilot.json"
    realm = json.loads(realm_file.read_text(encoding="utf-8"))
    assert {r["name"] for r in realm["roles"]["realm"]} == set(REALM_ROLE.values())
    for u in realm["users"]:  # fake demo accounts only: password <username>-dev-pw
        assert u["credentials"][0]["value"] == f"{u['username']}-dev-pw" and u["email"].endswith(".test")
    web = next(c for c in realm["clients"] if c["clientId"] == "claimpilot-web")
    assert web["publicClient"] and web["attributes"]["pkce.code.challenge.method"] == "S256"
    assert not web["directAccessGrantsEnabled"]  # the browser client cannot trade a password for a token


# --------------------------------------------------------------------------- identifiers in free text (D23)
def _identifiers(patient_id):
    p = fhir.load_patient(patient_id).patient
    given = p["name"][0]["given"][0]
    return given, re.sub(r"\d+$", "", given), p["name"][0]["family"]


def test_patient_identifiers_are_removed_from_a_decision_reason(client, case_by_id):
    case = case_by_id["case-002"]
    rid = submit(client, case).json()["id"]
    synthea, plain, family = _identifiers(case["patient_id"])
    reason = f"Spoke to {plain} {family} on 555-777-1212; sleep study of 2026-11-01 still missing."
    r = client.post(f"/api/requests/{rid}/decision", json={"decision": "pend", "reason": reason}, headers=NURSE)
    assert r.status_code == 201 and r.json()["identifiers_removed"] is True
    saved = r.json()["decisions"][-1]["reason"]
    assert plain not in saved and family not in saved and "555-777-1212" not in saved
    assert "2026-11-01" in saved and "sleep study" in saved  # the clinical content stays
    logged = audit_events(client, request_id=rid)[0]
    assert logged["details"]["reason"] == saved and logged["details"]["identifiers_removed_from_reason"] is True


def test_a_clean_reason_is_kept_word_for_word(client, case_by_id):
    rid = submit(client, case_by_id["case-002"]).json()["id"]
    reason = "AHI 22 on the home sleep test; adherence plan documented."
    r = client.post(f"/api/requests/{rid}/decision", json={"decision": "pend", "reason": reason}, headers=NURSE)
    assert r.json()["identifiers_removed"] is False and r.json()["decisions"][-1]["reason"] == reason


def test_a_denial_reason_that_was_only_identifiers_is_too_short(client, case_by_id):
    case = case_by_id["case-002"]
    rid = submit(client, case).json()["id"]
    _, plain, family = _identifiers(case["patient_id"])
    reason = f"{plain} {family} 555-777-1212"
    r = client.post(f"/api/requests/{rid}/decision", json={"decision": "deny", "reason": reason}, headers=MD)
    assert r.status_code == 422 and "reason" in r.json()["detail"]


def test_patient_identifiers_are_removed_from_intake_notes(client, case_by_id):
    case = case_by_id["case-002"]
    _, plain, family = _identifiers(case["patient_id"])
    r = submit(client, case, notes=f"Call {plain} {family} at 555-777-1212 about the mask fitting.")
    assert r.status_code == 201 and r.json()["identifiers_removed"] is True
    assert family not in r.json()["notes"] and "mask fitting" in r.json()["notes"]


# --------------------------------------------------------------------------- patient list access (D20)
def test_opening_the_patient_list_is_audited(client):
    rows = client.get("/api/patients", headers=who("intake", "maya")).json()
    ev = audit_events(client, limit=1)[0]
    assert ev["action"] == "patient.list_viewed" and ev["actor"] == "maya"
    assert ev["details"] == {"role": "intake", "patients_shown": len(rows)}


# --------------------------------------------------------------------------- policy editions (D24, D25)
def _mmddyyyy(d: date) -> str:
    return d.strftime("%m/%d/%Y")


@pytest.fixture
def policy_dir(tmp_path, monkeypatch, case_by_id):
    """A private copy of the policy files, so a test can publish editions."""
    for c in case_by_id.values():
        fhir.load_patient(c["patient_id"])  # cache patients before data_dir moves
    shutil.copytree(settings.data_dir + "/policies", tmp_path / "policies")
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    policies.reload_policies()
    yield tmp_path / "policies"
    monkeypatch.undo()
    policies.reload_policies()
    with session_factory()() as s:  # put the chunk table back as the real files describe it
        from claimpilot.api import _sync_chunks

        _sync_chunks(s)
        s.commit()


def publish_cpap_v4(policy_dir, effective: date, drop_type_iv=False):
    doc = json.loads((policy_dir / "cpap.json").read_text(encoding="utf-8"))
    doc["document_version"] = 4
    doc["effective_date"] = _mmddyyyy(effective)
    text = html.unescape(html.unescape(doc["indications_limitations"]))
    text = text.replace("greater than or equal to 15 events per hour", "greater than or equal to 10 events per hour")
    if drop_type_iv:
        text, n = re.subn(r"<li>\s*unattended HST with a Type IV.*?</li>", "", text, flags=re.S)
        assert n == 1
    doc["indications_limitations"] = text
    (policy_dir / "editions").mkdir(exist_ok=True)
    (policy_dir / "editions" / "cpap-v4.json").write_text(json.dumps(doc), encoding="utf-8")


def test_the_edition_in_force_on_the_date_of_service_applies(client, case_by_id, policy_dir):
    case = case_by_id["case-002"]
    asked = date.fromisoformat(case["request_date"])
    publish_cpap_v4(policy_dir, effective=asked + timedelta(days=15))
    policies.reload_policies()
    assert [e["version"] for e in policies.editions_summary("cpap")] == ["3", "4"]

    before = submit(client, case, service_date=(asked + timedelta(days=10)).isoformat()).json()
    assert before["result"]["policy"]["version"] == "3"
    assert before["policy_status"]["changed"] is False
    assert before["policy_status"]["newer_edition"]["version"] == "4"  # shown, but it does not apply
    client.post(f"/api/requests/{before['id']}/decision", json={"decision": "pend"}, headers=NURSE)
    with session_factory()() as s:
        s.execute(update(PriorAuthRequest).values(status="decided"))
        s.commit()

    after = submit(client, case, service_date=(asked + timedelta(days=20)).isoformat()).json()
    assert after["result"]["policy"]["version"] == "4" and after["service_date"] == str(asked + timedelta(days=20))
    assert after["policy_status"]["newer_edition"] is None
    assert after["policy_status"]["checklist_outdated"] is True  # the checklist was written for v3


def test_a_new_edition_that_applies_still_raises_the_warning(client, case_by_id, policy_dir):
    case = case_by_id["case-002"]
    asked = date.fromisoformat(case["request_date"])
    served = asked + timedelta(days=20)
    rid = submit(client, case, service_date=served.isoformat()).json()["id"]  # reviewed under v3
    publish_cpap_v4(policy_dir, effective=asked + timedelta(days=15))  # published later, applies to it
    policies.reload_policies()
    status = client.get(f"/api/requests/{rid}", headers=NURSE).json()["policy_status"]
    assert status["changed"] is True and status["reviewed_with"]["version"] == "3"
    assert status["current"]["version"] == "4"
    rerun = client.post(f"/api/requests/{rid}/rereview", headers=NURSE).json()
    assert rerun["result"]["policy"]["version"] == "4" and rerun["policy_status"]["changed"] is False


def test_a_date_of_service_older_than_every_edition_uses_the_earliest_and_says_so(client, case_by_id):
    case = case_by_id["case-009"]  # oxygen request from January 2021; NCD 240.2 v2 took effect in September
    r = submit(client, case).json()
    assert r["result"]["policy"]["in_force_on_service_date"] is False
    assert r["policy_status"]["in_force_on_service_date"] is False


def test_a_date_of_service_more_than_a_year_ahead_is_refused(client, case_by_id):
    case = case_by_id["case-002"]
    far = date.fromisoformat(case["request_date"]) + timedelta(days=400)
    assert submit(client, case, service_date=far.isoformat()).status_code == 422


def test_two_files_claiming_one_version_with_different_text_are_refused(client, policy_dir):
    doc = json.loads((policy_dir / "cpap.json").read_text(encoding="utf-8"))
    doc["indications_limitations"] += "<p>An extra paragraph nobody versioned.</p>"
    (policy_dir / "cpap-copy.json").write_text(json.dumps(doc), encoding="utf-8")
    r = client.post("/api/policies/reload", headers=ADMIN)
    assert r.status_code == 422 and "version 3" in r.json()["detail"]
    (policy_dir / "cpap-copy.json").unlink()
    policies.reload_policies()


def test_the_policy_endpoint_serves_the_edition_of_a_given_day(client, case_by_id, policy_dir):
    asked = date.fromisoformat(case_by_id["case-002"]["request_date"])
    publish_cpap_v4(policy_dir, effective=asked + timedelta(days=15))
    policies.reload_policies()
    old = client.get(f"/api/policies/cpap?on={asked}").json()
    new = client.get(f"/api/policies/cpap?on={asked + timedelta(days=30)}").json()
    assert (old["version"], new["version"]) == ("3", "4")
    assert client.get("/api/policies/cpap?on=1990-01-01").status_code == 404


# --------------------------------------------------------------------------- stale policy chunks (D26)
def _chunk_keys():
    with session_factory()() as s:
        return set(s.execute(select(PolicyChunk.clause_id)).scalars())


def test_reloading_policies_deletes_chunks_no_edition_contains(client, case_by_id, policy_dir):
    with session_factory()() as s:  # a row from before editions existed (no "@v" key) and a dropped clause
        s.merge(
            PolicyChunk(
                clause_id="240.4:B.9",
                service="cpap",
                policy_id="240.4",
                path="B.9",
                text="old clause",
                context="",
                embedder="hash",
                version="",
            )
        )
        s.commit()
    asked = date.fromisoformat(case_by_id["case-002"]["request_date"])
    # the payer replaces v3 outright with a v4 that drops the Type IV home sleep test
    publish_cpap_v4(policy_dir, effective=asked - timedelta(days=30), drop_type_iv=True)
    (policy_dir / "cpap.json").unlink()
    assert "240.4:B.3.d@v3" in _chunk_keys()

    r = client.post("/api/policies/reload", headers=ADMIN)
    assert r.status_code == 200 and r.json()["chunks_removed"] >= 2
    keys = _chunk_keys()
    assert "240.4:B.9" not in keys and not any(k.endswith("@v3") and k.startswith("240.4:") for k in keys)
    assert "240.4:B.3.c@v4" in keys and "240.4:B.3.d@v4" not in keys
    logged = audit_events(client, limit=1)[0]["details"]["chunks_removed"]
    assert "240.4:B.9" in logged and "240.4:B.3.d@v3" in logged
    # and the review cannot cite the dropped clause any more
    out = submit(client, case_by_id["case-002"]).json()
    cited = {c["clause_id"] for crit in out["result"]["criteria"] for c in crit["retrieved_clauses"]}
    assert "240.4:B.3.d" not in cited and out["result"]["policy"]["version"] == "4"
