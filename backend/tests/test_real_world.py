"""Regression tests for the real-world scenario pass (docs/scenarios.md, docs/edge-cases.md).

Each test names the edge case it pins down. They run offline: fake judge, hash embedder,
throwaway SQLite (see conftest.py).
"""

import json
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from claimpilot import engine, fhir, llm, policies
from claimpilot.api import app
from claimpilot.llm import FakeJudge, LLMError, Verdict
from claimpilot.store import PriorAuthRequest, session_factory


def who(role, name=None):
    return {"X-ClaimPilot-User": name or f"{role}.demo", "X-ClaimPilot-Role": role}


INTAKE, NURSE, MD, COMPLIANCE = who("intake"), who("nurse"), who("physician"), who("compliance")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_open_requests(client):  # `client` starts the app, which creates the tables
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


# --------------------------------------------------------------------------- roles
def test_no_identity_no_patient_data(client, case_by_id):
    assert client.get("/api/patients").status_code == 401
    assert client.get("/api/requests").status_code == 401
    assert submit(client, case_by_id["case-002"], headers={}).status_code == 401
    bad_role = {"X-ClaimPilot-User": "x", "X-ClaimPilot-Role": "admin"}
    assert client.get("/api/requests", headers=bad_role).status_code == 401


def test_role_boundaries(client, case_by_id):
    rid = submit(client, case_by_id["case-002"]).json()["id"]
    # intake and compliance cannot decide; compliance cannot submit
    assert client.post(f"/api/requests/{rid}/decision", json={"decision": "pend"}, headers=INTAKE).status_code == 403
    assert (
        client.post(f"/api/requests/{rid}/decision", json={"decision": "pend"}, headers=COMPLIANCE).status_code == 403
    )
    assert submit(client, case_by_id["case-003"], headers=COMPLIANCE).status_code == 403
    # only compliance reads the full audit log; reviewers read one request's trail
    assert client.get("/api/audit", headers=NURSE).status_code == 403
    assert client.get(f"/api/audit?request_id={rid}", headers=NURSE).status_code == 200
    assert client.get(f"/api/audit?request_id={rid}", headers=INTAKE).status_code == 403
    assert client.get("/api/audit/verify", headers=MD).status_code == 403
    assert client.get("/api/audit", headers=COMPLIANCE).status_code == 200


def test_a_nurse_cannot_deny_but_a_physician_can(client, case_by_id):
    rid = submit(client, case_by_id["case-025"]).json()["id"]  # bariatric, BMI not met -> likely_deny
    r = client.post(
        f"/api/requests/{rid}/decision", json={"decision": "deny", "reason": "BMI 31 is below 35."}, headers=NURSE
    )
    assert r.status_code == 403 and "physician" in r.json()["detail"]
    r = client.post(
        f"/api/requests/{rid}/decision", json={"decision": "deny", "reason": "BMI 31 is below 35."}, headers=MD
    )
    assert r.status_code == 201 and r.json()["status"] == "decided"


def test_nobody_decides_their_own_submission(client, case_by_id):
    rid = submit(client, case_by_id["case-002"], headers=NURSE).json()["id"]
    r = client.post(f"/api/requests/{rid}/decision", json={"decision": "pend"}, headers=NURSE)
    assert r.status_code == 403 and "submitted" in r.json()["detail"]
    assert client.post(f"/api/requests/{rid}/decision", json={"decision": "pend"}, headers=MD).status_code == 201


def test_the_ai_never_makes_the_final_decision(client, case_by_id):
    r = submit(client, case_by_id["case-009"]).json()  # oxygen, every criterion met -> likely_approve
    assert r["recommendation"] == "likely_approve"
    assert r["status"] == "pending_review" and r["decisions"] == []  # still waits for a person
    assert r["result"]["disclaimer"].endswith("makes the final decision.")


# --------------------------------------------------------------------------- intake rules
def test_duplicate_open_request_is_refused_with_the_existing_id(client, case_by_id):
    first = submit(client, case_by_id["case-002"]).json()
    again = submit(client, case_by_id["case-002"])
    assert again.status_code == 409 and f"#{first['id']}" in again.json()["detail"]


def test_concurrent_double_submit_creates_one_request(client, case_by_id):
    from concurrent.futures import ThreadPoolExecutor

    case = case_by_id["case-003"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = sorted(pool.map(lambda _: submit(client, case).status_code, range(4)))
    assert codes.count(201) == 1 and codes.count(409) == 3


def test_resubmission_after_denial_links_to_the_denial(client, case_by_id):
    case = case_by_id["case-025"]
    denied = submit(client, case).json()["id"]
    client.post(
        f"/api/requests/{denied}/decision",
        json={"decision": "deny", "reason": "BMI 31 is below the 35 threshold."},
        headers=MD,
    )
    re_ = submit(client, case, resubmission_of=denied, notes="New BMI measurement attached.")
    assert re_.status_code == 201
    prev = re_.json()["previous_request"]
    assert prev["id"] == denied and prev["decision"] == "deny" and "35" in prev["reason"]


def test_resubmission_must_point_at_a_denial_for_the_same_patient_and_service(client, case_by_id):
    open_one = submit(client, case_by_id["case-002"]).json()["id"]
    r = submit(client, case_by_id["case-031"], resubmission_of=open_one)  # other patient/service, not denied
    assert r.status_code == 422


def test_expedited_needs_a_reason_and_gets_a_72_hour_deadline(client, case_by_id):
    case = case_by_id["case-012"]
    assert submit(client, case, priority="expedited").status_code == 422
    r = submit(client, case, priority="expedited", expedite_reason="Discharged yesterday on oxygen; SpO2 86%.")
    assert r.status_code == 201
    body = r.json()
    from datetime import datetime

    hours = (datetime.fromisoformat(body["due_at"]) - datetime.fromisoformat(body["created_at"])).total_seconds() / 3600
    assert hours == 72
    queue = client.get("/api/requests", headers=NURSE).json()
    assert queue[0]["id"] == body["id"]  # expedited work is at the top of the queue


def test_future_request_date_is_refused(client, case_by_id):
    case = dict(case_by_id["case-002"], request_date=(date.today() + timedelta(days=3)).isoformat())
    assert submit(client, case).status_code == 422


# --------------------------------------------------------------------------- policy change
def test_policy_change_is_flagged_and_a_rerun_uses_the_new_version(client, case_by_id, tmp_path, monkeypatch):
    import shutil

    from claimpilot.config import settings

    case = case_by_id["case-002"]
    fhir.load_patient(case["patient_id"])  # cached now; only the policies move to tmp_path
    shutil.copytree(settings.data_dir + "/policies", tmp_path / "policies")
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    policies.reload_policies()
    try:
        first = submit(client, case).json()
        rid = first["id"]
        assert first["policy_status"]["checklist_outdated"] is False
        f = tmp_path / "policies" / "cpap.json"
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["document_version"] = 4
        doc["indications_limitations"] = doc["indications_limitations"].replace(
            "greater than or equal to 15 events per hour", "greater than or equal to 10 events per hour"
        )
        f.write_text(json.dumps(doc), encoding="utf-8")
        policies.reload_policies()  # what a deploy of new policy files does

        r = client.get(f"/api/requests/{rid}", headers=NURSE).json()
        assert r["policy_status"]["changed"] is True
        assert r["policy_status"]["reviewed_with"]["version"] == "3" and r["policy_status"]["current"]["version"] == "4"
        rr = client.post(f"/api/requests/{rid}/rereview", headers=NURSE)
        assert rr.status_code == 200
        body = rr.json()
        assert body["policy_status"]["changed"] is False and len(body["reviews"]) == 2
        # the AHI threshold in the hand-written checklist is still 15: the re-run must say so
        assert body["policy_status"]["checklist_outdated"] is True
        assert body["policy_status"]["checklist_written_for"]["version"] == "3"
        events = client.get(f"/api/audit?request_id={rid}", headers=COMPLIANCE).json()
        rerun = next(e for e in events if e["action"] == "recommendation.rerun")
        assert rerun["details"]["previous_policy_version"] == "3" and rerun["details"]["policy_version"] == "4"
    finally:
        monkeypatch.undo()
        policies.reload_policies()


def test_every_checklist_matches_the_policy_it_was_written_from():
    """Fails when someone updates a policy file without re-reading the criterion checklist. Fix:
    review criteria.py against the new text, then update CHECKLIST_WRITTEN_FOR."""
    from claimpilot.criteria import CHECKLIST_WRITTEN_FOR, SERVICES

    assert set(CHECKLIST_WRITTEN_FOR) == set(SERVICES)
    for service, pin in CHECKLIST_WRITTEN_FOR.items():
        now = policies.policy_version(service)
        assert (pin["version"], pin["content_sha256"]) == (now["version"], now["content_sha256"]), service


def test_rerun_retries_a_failed_review(client, case_by_id, monkeypatch):
    real = engine.review

    def down(*a, **k):
        raise LLMError("claude_code: no answer within 240s")

    monkeypatch.setattr(engine, "review", down)
    r = submit(client, case_by_id["case-031"])
    assert r.status_code == 502 and "no answer" in r.json()["detail"]
    rid = client.get("/api/requests", headers=NURSE).json()[0]["id"]
    monkeypatch.setattr(engine, "review", real)
    rr = client.post(f"/api/requests/{rid}/rereview", headers=NURSE)
    assert rr.status_code == 200 and rr.json()["status"] == "pending_review" and rr.json()["recommendation"]


# --------------------------------------------------------------------------- FHIR data quality
def _bundle(*resources, birth="1960-05-01"):
    patient = {
        "resourceType": "Patient",
        "id": "test-patient-1",
        "name": [{"given": ["Rosalind123"], "family": "Quill456"}],
        "birthDate": birth,
        "gender": "female",
        "telecom": [{"value": "555-201-3344"}],
        "address": [{"line": ["12 Elm Street"], "city": "Springfield", "postalCode": "01105"}],
        "identifier": [{"value": "MRN-778812"}],
    }
    return {"entry": [{"resource": patient}] + [{"resource": r} for r in resources]}


def test_unknown_codes_are_shown_not_dropped():
    rec = fhir.facts_from_bundle(
        _bundle(
            {
                "resourceType": "Condition",
                "id": "c1",
                "code": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "Z99.89"}]},
                "clinicalStatus": {"coding": [{"code": "active"}]},
            },
            {"resourceType": "Procedure", "id": "p1", "code": {"coding": [{"system": "urn:local", "code": "X-17"}]}},
        )
    )
    texts = [f.text for f in rec.facts]
    assert any("unrecognized code ICD-10-CM Z99.89" in t for t in texts)
    assert any("unrecognized code local X-17" in t or "unrecognized code urn:local X-17" in t for t in texts)


def test_a_status_code_without_display_text_stays_a_plain_status():
    """Found in the UI during the scenario run: Synthea writes clinicalStatus as a bare code, and the
    unknown-code fallback briefly turned "active" into "unrecognized code condition-clinical active"."""
    rec = fhir.facts_from_bundle(
        _bundle(
            {
                "resourceType": "Condition",
                "id": "c1",
                "code": {"text": "Obstructive sleep apnea"},
                "clinicalStatus": {
                    "coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]
                },
            }
        )
    )
    assert rec.facts[0].text == "Diagnosis: Obstructive sleep apnea (status: active)"


def test_entered_in_error_and_empty_values_are_not_evidence():
    rec = fhir.facts_from_bundle(
        _bundle(
            {
                "resourceType": "Condition",
                "id": "c-err",
                "code": {"text": "Obstructive sleep apnea"},
                "verificationStatus": {"coding": [{"code": "entered-in-error"}]},
            },
            {
                "resourceType": "Observation",
                "id": "o-err",
                "status": "entered-in-error",
                "code": {"text": "Oxygen saturation in Arterial blood"},
                "valueQuantity": {"value": 84, "unit": "%"},
            },
            {
                "resourceType": "Observation",
                "id": "o-empty",
                "status": "final",
                "code": {"text": "Oxygen saturation in Arterial blood"},
                "valueQuantity": {"unit": "%"},
            },
            {"resourceType": "Observation", "code": {"text": "no id at all"}, "valueQuantity": {"value": 1}},
        )
    )
    assert rec.facts == []


def test_contradictory_records_are_both_shown_to_the_reviewer():
    rec = fhir.facts_from_bundle(
        _bundle(
            {
                "resourceType": "Condition",
                "id": "a",
                "code": {"text": "Chronic obstructive lung disease"},
                "clinicalStatus": {"coding": [{"code": "active"}]},
                "onsetDateTime": "2020-01-01",
            },
            {
                "resourceType": "Condition",
                "id": "b",
                "code": {"text": "Chronic obstructive lung disease"},
                "clinicalStatus": {"coding": [{"code": "resolved"}]},
                "onsetDateTime": "2019-01-01",
                "abatementDateTime": "2021-06-01",
            },
        )
    )
    kept = engine.condense_facts(rec.facts)
    assert {f.ref for f in kept} == {"Condition/a", "Condition/b"}  # neither silently wins


def test_malformed_bundle_is_a_clean_not_found(tmp_path, monkeypatch):
    from claimpilot.config import settings

    (tmp_path / "patients").mkdir()
    (tmp_path / "patients" / "broken-1.json").write_text('{"entry": [{"resource": "oops"}]}', encoding="utf-8")
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    fhir.load_patient.cache_clear()
    try:
        with pytest.raises(KeyError):
            fhir.load_patient("broken-1")
    finally:
        monkeypatch.undo()
        fhir.load_patient.cache_clear()


# --------------------------------------------------------------------------- PHI and very long records
class CapturingJudge(FakeJudge):
    name = "capture"

    def __init__(self):
        self.prompts: list[str] = []

    def judge(self, inp, guard):
        self.prompts.append(llm.SYSTEM_PROMPT + llm.render_prompt(inp))
        return super().judge(inp, guard)


def _patient_with_phi_in_text(n_extra=0):
    leaky = [
        {
            "resourceType": "Observation",
            "id": "o-note",
            "status": "final",
            "effectiveDateTime": "2026-11-02",
            "code": {"text": "Sleep study note for Rosalind123 Quill456, call 555-201-3344, SSN 123-45-6789"},
            "valueCodeableConcept": {
                "text": "AHI 22 on 2026-11-01 at 12 Elm Street, Springfield 01105-1234, rosalind@example.com, MRN-778812"
            },
        },
        {
            "resourceType": "Condition",
            "id": "c-osa",
            "code": {"text": "Obstructive sleep apnea"},
            "clinicalStatus": {"coding": [{"code": "active"}]},
            "onsetDateTime": "2026-10-01",
        },
    ]
    vitals = [
        {
            "resourceType": "Observation",
            "id": f"v{i}",
            "status": "final",
            "effectiveDateTime": (date(2000, 1, 1) + timedelta(days=i % 9000)).isoformat(),
            "code": {"text": f"Heart rate panel {i % 40}"},
            "valueQuantity": {"value": 60 + i % 30, "unit": "/min"},
        }
        for i in range(n_extra)
    ]
    return fhir.facts_from_bundle(_bundle(*leaky, *vitals))


def test_phi_in_record_text_never_reaches_the_prompt(monkeypatch):
    rec = _patient_with_phi_in_text()
    monkeypatch.setattr(engine, "load_patient", lambda _pid: rec)
    judge = CapturingJudge()
    result = engine.review(rec.patient_id, "cpap", date(2026, 12, 1), judge=judge)
    sent = "\n".join(judge.prompts)
    for secret in (
        "Rosalind",
        "Quill",
        "555-201-3344",
        "123-45-6789",
        "12 Elm Street",
        "Springfield",
        "01105",
        "rosalind@example.com",
        "MRN-778812",
        "2026-11-01",
        "1960-05-01",
        "test-patient-1",
    ):
        assert secret not in sent, secret
    assert "AHI 22" in sent  # the clinical content survives redaction
    # the stored result keeps what the model saw (redacted), never the raw identifiers
    stored = json.dumps([c["facts_shown"] for c in result["criteria"]])
    assert "Rosalind" not in stored and "555-201-3344" not in stored


def test_intake_notes_are_never_sent_to_the_model(client, case_by_id, monkeypatch):
    seen = []
    real = engine.review

    def spy(patient_id, service, request_date, judge=None):
        j = CapturingJudge()
        out = real(patient_id, service, request_date, judge=j)
        seen.extend(j.prompts)
        return out

    monkeypatch.setattr(engine, "review", spy)
    r = submit(client, case_by_id["case-031"], notes="Patient SSN 987-65-4321, cell 555-777-1212")
    assert r.status_code == 201 and seen
    assert not any("987-65-4321" in p or "555-777-1212" in p for p in seen)


def test_a_very_long_record_keeps_the_prompt_bounded(monkeypatch):
    rec = _patient_with_phi_in_text(n_extra=20_000)
    monkeypatch.setattr(engine, "load_patient", lambda _pid: rec)
    judge = CapturingJudge()
    result = engine.review(rec.patient_id, "cpap", date(2026, 12, 1), judge=judge)
    assert len(rec.facts) > 20_000
    assert result["facts_considered"] < 200  # condensed: the latest 3 of each kind of fact
    assert max(len(p) for p in judge.prompts) < 12_000  # every prompt stays small


# --------------------------------------------------------------------------- LLM failures
def test_a_judge_folder_still_in_use_does_not_fail_the_review():
    """Found in the real-Claude scenario run on Windows: the CLI's child process still held the
    temp folder when Python deleted it (WinError 32), and a good answer became a 500."""
    import os

    with llm.ClaudeCodeJudge.workdir() as tmp:
        held = open(os.path.join(tmp, "busy.txt"), "w")  # noqa: SIM115 - left open on purpose
    held.close()  # reaching this line means leaving the block did not raise


def test_malformed_model_output_abstains_after_one_retry():
    answers = iter(['{"status": "maybe"}', "I think it is met."])
    judge = llm.ClaudeCodeJudge(cli="claude", runner=lambda prompt: {"result": next(answers)})
    v = judge.judge(
        llm.JudgeInput(
            "x", "q?", "g", [{"id": "C1", "label": "L", "text": "t"}], [{"id": "E1", "text": "f", "when": "day -1"}]
        ),
        guard=lambda _t: None,
    )
    assert v.status == "insufficient" and judge.calls == 2


def test_a_verdict_citing_ids_it_was_never_shown_is_downgraded(monkeypatch):
    class Bluffer(FakeJudge):
        name = "bluffer"

        def judge(self, inp, guard):
            return Verdict(status="met", evidence_ids=["E999"], clause_ids=["C9"], rationale="trust me")

    rec = _patient_with_phi_in_text()
    monkeypatch.setattr(engine, "load_patient", lambda _pid: rec)
    result = engine.review(rec.patient_id, "cpap", date(2026, 12, 1), judge=Bluffer())
    assert all(c["status"] == "insufficient" and c["model_status"] == "met" for c in result["criteria"])
    assert result["recommendation"] == "needs_more_info"


def test_model_timeout_is_a_clear_502_and_the_request_is_kept(client, case_by_id, monkeypatch):
    def slow(*a, **k):
        raise LLMError("claude_code: no answer within 240s")

    monkeypatch.setattr(engine, "review", slow)
    r = submit(client, case_by_id["case-032"])
    assert r.status_code == 502
    row = client.get("/api/requests", headers=NURSE).json()[0]
    assert row["status"] == "review_failed"
    assert re.search(r"llm\.error", json.dumps(client.get(f"/api/audit?request_id={row['id']}", headers=NURSE).json()))
