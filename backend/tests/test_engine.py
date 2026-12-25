"""The review pipeline: citation validation, abstention, aggregation, no future data."""

from datetime import date

import pytest

from claimpilot.criteria import CRITERIA, SERVICES, criteria_for
from claimpilot.engine import aggregate, condense_facts, patient_view, review
from claimpilot.fhir import Fact
from claimpilot.llm import FakeJudge, Verdict, get_judge

ON = date(2026, 12, 20)


class FixedJudge:
    """Returns one canned verdict for every criterion."""

    name = "fixed"

    def __init__(self, verdict: Verdict):
        self.verdict = verdict

    def judge(self, inp, guard):
        guard(inp.question)
        return self.verdict


def test_every_service_has_criteria_and_unique_ids():
    assert all(criteria_for(s) for s in SERVICES)
    assert len({c.id for c in CRITERIA}) == len(CRITERIA)


def test_offline_default_judge_is_fake():
    assert get_judge().name.startswith("fake")


def test_hallucinated_citations_are_dropped_and_verdict_downgraded(case_by_id):
    c = case_by_id["case-022"]
    judge = FixedJudge(Verdict(status="met", evidence_ids=["E9999"], clause_ids=["C7"], rationale="made up"))
    out = review(c["patient_id"], c["service"], date.fromisoformat(c["request_date"]), judge)
    for crit in out["criteria"]:
        assert crit["status"] == "insufficient"  # abstain rather than bluff
        assert crit["model_status"] == "met"
        assert set(crit["invalid_citations"]) == {"E9999", "C7"}
        assert "Downgraded" in crit["note"]
    assert out["recommendation"] == "needs_more_info"


def test_valid_citations_are_resolved_to_fhir_refs(case_by_id):
    c = case_by_id["case-022"]
    out = review(c["patient_id"], c["service"], date.fromisoformat(c["request_date"]), FakeJudge())
    bmi = next(x for x in out["criteria"] if x["criterion_id"] == "bar.bmi")
    assert bmi["status"] == "met"
    assert bmi["evidence"][0]["ref"].startswith("Observation/")
    assert bmi["clauses"][0]["clause_id"].startswith("100.1:")


def test_aggregation_rules():
    mk = lambda *s: [{"status": x, "required": True} for x in s]  # noqa: E731
    assert aggregate(mk("met", "met")) == "likely_approve"
    assert aggregate(mk("met", "insufficient")) == "needs_more_info"
    assert aggregate(mk("met", "not_met", "insufficient")) == "likely_deny"


def test_no_facts_from_after_the_request_date(case_by_id):
    c = case_by_id["case-009"]  # request in Jan 2021; the patient has years of later data
    on = date.fromisoformat(c["request_date"])
    view = patient_view(c["patient_id"], on)
    assert all(f.when is None or f.when <= on for f in view.facts)


def test_condense_keeps_most_recent_values():
    facts = [
        Fact(f"Observation/{i}", "observation", f"BMI: {30 + i} kg/m2", date(2020 + i, 1, 1), 30 + i) for i in range(6)
    ]
    kept = condense_facts(facts, per_name=3)
    assert [f.value for f in kept] == [35, 34, 33]


def test_stale_oxygen_test_is_the_known_fake_judge_failure(case_by_id):
    """Documented limitation: the heuristic judge ignores dates, so a years-old low SpO2
    still reads as 'met'. The real model is expected to catch it; the eval tracks it."""
    c = case_by_id["case-016"]
    out = review(c["patient_id"], c["service"], date.fromisoformat(c["request_date"]), FakeJudge())
    tn = next(x for x in out["criteria"] if x["criterion_id"] == "o2.time_of_need")
    assert c["criteria"]["o2.time_of_need"]["label"] == "not_met"
    assert tn["status"] == "met"
    shown_days = [f["when"] for f in tn["facts_shown"] if "Oxygen saturation" in f["text"]]
    assert any(int(d.split()[1]) < -365 for d in shown_days if d.startswith("day"))  # the model is shown how old it is


class SpyJudge:
    """Cites a real alias that was NOT in this criterion's prompt, and records what it was shown."""

    name = "spy"

    def __init__(self):
        self.shown: list[set[str]] = []

    def judge(self, inp, guard):
        ids = {f["id"] for f in inp.facts}
        self.shown.append(ids)
        unshown = next(f"E{i}" for i in range(1, 10_000) if f"E{i}" not in ids)
        return Verdict(status="met", evidence_ids=[unshown], clause_ids=[inp.clauses[0]["id"]], rationale="x")


def test_a_real_alias_that_was_not_shown_is_not_a_valid_citation(case_by_id):
    c = case_by_id["case-022"]
    out = review(c["patient_id"], c["service"], date.fromisoformat(c["request_date"]), SpyJudge())
    for crit in out["criteria"]:
        assert crit["status"] == "insufficient" and crit["invalid_citations"]
        assert all(e["text"] != "(unknown)" for e in crit["evidence"])


def test_the_engine_guards_even_a_judge_that_forgets_to(case_by_id, monkeypatch):
    from claimpilot import engine
    from claimpilot.redaction import PHILeakError, RedactionContext

    calls = []

    class CarelessJudge:
        name = "careless"

        def judge(self, inp, guard):  # never calls guard
            calls.append(1)
            return Verdict(status="insufficient", rationale="x")

    def leaky_guard(self, payload):
        raise PHILeakError("leak")

    monkeypatch.setattr(RedactionContext, "assert_no_phi", leaky_guard)
    c = case_by_id["case-022"]
    with pytest.raises(PHILeakError):
        engine.review(c["patient_id"], c["service"], date.fromisoformat(c["request_date"]), CarelessJudge())
    assert calls == []  # blocked before the judge ran
