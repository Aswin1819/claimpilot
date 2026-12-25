"""The eval set itself: schema, frozen labels, and the scoring maths."""

import importlib.util
import json
from collections import Counter
from datetime import date

from conftest import ROOT

from claimpilot.criteria import criteria_for
from claimpilot.fhir import load_patient

spec = importlib.util.spec_from_file_location("build_cases", ROOT / "evals" / "build_cases.py")
build_cases = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_cases)
spec2 = importlib.util.spec_from_file_location("run_evals", ROOT / "evals" / "run_evals.py")
run_evals = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(run_evals)


def test_cases_cover_every_service_and_label(cases):
    assert len(cases) >= 35
    assert set(Counter(c["service"] for c in cases)) == {
        "cpap",
        "home_oxygen",
        "bariatric_surgery",
        "ldct_lung_screening",
    }
    assert {c["expected_recommendation"] for c in cases} == {"likely_approve", "needs_more_info", "likely_deny"}


def test_each_case_labels_exactly_its_services_criteria(cases):
    for c in cases:
        assert set(c["criteria"]) == {x.id for x in criteria_for(c["service"])}
        for v in c["criteria"].values():
            assert v["label"] in ("met", "not_met", "insufficient") and v["gold_clauses"] and v["why"]


def test_frozen_labels_match_the_documented_rules(cases):
    """If someone edits a rule, cases.jsonl must be regenerated on purpose (and reviewed)."""
    for c in cases:
        fresh = build_cases.label_case(
            load_patient(c["patient_id"]), c["service"], date.fromisoformat(c["request_date"])
        )
        assert {k: v["label"] for k, v in fresh.items()} == {k: v["label"] for k, v in c["criteria"].items()}, c[
            "case_id"
        ]


def test_numbers_grounded():
    assert run_evals.numbers_grounded("BMI is 35.76, threshold 35", ["BMI: 35.76 kg/m2", "BMI 35 or higher"])
    assert not run_evals.numbers_grounded("BMI is 41", ["BMI: 35.76 kg/m2"])


def test_score_on_a_tiny_hand_made_example():
    case = {
        "case_id": "x",
        "service": "bariatric_surgery",
        "expected_recommendation": "likely_deny",
        "request_date": "2026-12-01",
        "criteria": {
            "bar.bmi": {"label": "not_met", "gold_clauses": ["100.1:D.a"], "gold_evidence": ["Observation/1"]}
        },
    }
    out = {
        "recommendation": "likely_deny",
        "criteria": [
            {
                "criterion_id": "bar.bmi",
                "status": "not_met",
                "note": "",
                "invalid_citations": [],
                "rationale": "Latest BMI 30.2 is below 35.",
                "evidence": [{"ref": "Observation/1", "text": "BMI: 30.2 kg/m2"}],
                "clauses": [{"clause_id": "100.1:D.a", "text": "BMI >= 35 kg/m2"}],
                "retrieved_clauses": [{"clause_id": "100.1:D.a"}],
            }
        ],
    }
    m = run_evals.score([case], {"x": out})
    assert m["criterion_accuracy"] == 1.0 and m["clause_citation_precision"] == 1.0
    assert m["evidence_citation_precision"] == 1.0 and m["faithfulness"] == 1.0 and m["unsafe_approvals"] == 0


def test_thresholds_file_is_valid():
    th = json.loads((ROOT / "evals" / "thresholds.json").read_text())
    assert set(th) >= {"min", "max"}


def test_grounding_uses_the_cited_facts_as_the_model_saw_them():
    shown = [
        {"alias": "E1", "text": "Patient age 90 or older years on the request date; sex female", "when": "request day"},
        {"alias": "E5", "text": "Body mass index (BMI) [Ratio]: 35.76 kg/m2", "when": "day -128"},
        {"alias": "E7", "text": "Oxygen [Partial pressure] in Venous blood: 44.09 mm[Hg]", "when": "day -2"},
    ]
    c = {"facts_shown": shown, "evidence_aliases": ["E1", "E5"], "evidence": []}
    src = run_evals.cited_facts_as_shown(c, date(2026, 12, 20))
    assert run_evals.numbers_grounded("Age 90 or older; BMI 35.76 on day -128.", src)
    # a number from a fact that was shown but NOT cited is not grounded
    assert not run_evals.numbers_grounded("Venous PO2 44.09 is not arterial.", src)


def test_grounding_rebuilds_aliases_for_results_saved_before_they_existed():
    shown = [
        {"alias": "E9", "text": "Diagnosis: COVID-19 (status: resolved, resolved [day -2155])", "when": "day -2177"}
    ]
    c = {
        "facts_shown": shown,
        "evidence": [
            {
                "ref": "Condition/x",
                "text": "Diagnosis: COVID-19 (status: resolved, resolved 2021-01-24)",
                "date": "2020-12-26",
            }
        ],
    }
    src = run_evals.cited_facts_as_shown(c, date(2026, 12, 12))
    assert src == ["(day -2177) Diagnosis: COVID-19 (status: resolved, resolved [day -2155])"]
    assert run_evals.numbers_grounded("COVID on day -2177, resolved day -2155.", src)
