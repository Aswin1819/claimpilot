"""PHI redaction: the layer that decides what leaves the system. Tested hardest."""

from datetime import date

import pytest

from claimpilot.criteria import SERVICES
from claimpilot.engine import review
from claimpilot.fhir import Fact, list_patients, load_patient
from claimpilot.llm import FakeJudge, render_prompt
from claimpilot.redaction import PHILeakError, RedactionContext, demographics_line, safe_harbor_age

PID = "798610d8-1ec4-e100-5e76-0953312f4f6c"  # Synthea patient "Agustin437 Bauch723" (synthetic)
ON = date(2026, 12, 20)


@pytest.fixture
def ctx():
    return RedactionContext.for_patient(load_patient(PID), ON)


def test_scrubs_names_with_and_without_synthea_digits(ctx):
    out = ctx.scrub("Seen by Agustin437 Bauch723; Agustin reports snoring. Mr. Bauch agrees.")
    assert "Agustin" not in out and "Bauch" not in out
    assert "snoring" in out


def test_scrubs_identifiers_contact_and_address(ctx):
    text = "SSN 999-69-7600, MRN S99958794, phone 555-679-3962, lives at 453 Wolff Well, Melrose 02176, mail a@b.org"
    out = ctx.scrub(text)
    for secret in ("999-69-7600", "S99958794", "555-679-3962", "453 Wolff Well", "Melrose", "02176", "a@b.org"):
        assert secret not in out


def test_generic_patterns_without_patient_context():
    c = RedactionContext(request_date=ON)
    out = c.scrub(
        "call (617) 555-0100 or 617.555.0199; ssn 123-45-6789; id 0b1c2d3e-aaaa-bbbb-cccc-1234567890ab; zip 02139-4307"
    )
    assert "555-0100" not in out and "555-0199" not in out
    assert "123-45-6789" not in out and "0b1c2d3e" not in out and "02139-4307" not in out


def test_dates_become_offsets_from_request_date(ctx):
    assert ctx.scrub("tested 2026-12-18 and 12/01/2026") == "tested [day -2] and [day -19]"
    assert ctx.scrub("today 2026-12-20") == "today [request day]"


def test_birth_date_is_scrubbed_even_as_plain_text(ctx):
    assert "1978-10-07" not in ctx.scrub("DOB 1978-10-07")


def test_aliases_hide_resource_ids_and_resolve_back(ctx):
    a = ctx.alias("Observation/abc-123")
    assert a.startswith("E") and ctx.resolve(a) == "Observation/abc-123"
    assert ctx.alias("Observation/abc-123") == a  # stable


def test_fact_line_contains_no_absolute_date_or_id(ctx):
    line = ctx.fact_line(
        Fact("Observation/0b1c2d3e-aaaa-bbbb-cccc-1234567890ab", "observation", "BMI: 36 kg/m2", date(2026, 11, 20))
    )
    assert line == {"id": line["id"], "text": "BMI: 36 kg/m2", "when": "day -30"}


@pytest.mark.parametrize(
    "age,expected", [(45, "45"), (89, "89"), (90, "90 or older"), (104, "90 or older"), (None, "unknown")]
)
def test_safe_harbor_collapses_ages_over_89(age, expected):
    assert safe_harbor_age(age) == expected


def test_demographics_line_has_age_not_birthdate():
    rec = load_patient("277e995d-a4a3-1d51-9deb-c4f147240472")  # born 1922
    c = RedactionContext.for_patient(rec, ON)
    line = demographics_line(rec, c)
    assert "90 or older" in line["text"] and "1922" not in line["text"]


def test_guard_blocks_a_leak(ctx):
    with pytest.raises(PHILeakError):
        ctx.assert_no_phi("criterion ... patient Agustin437 has BMI 36")
    with pytest.raises(PHILeakError):
        ctx.assert_no_phi("ssn 999-69-7600")
    ctx.assert_no_phi("[E3] (day -2) Body mass index (BMI) [Ratio]: 36 kg/m2")  # clean text passes


class SpyJudge(FakeJudge):
    """Records the exact text each judge call would send."""

    def __init__(self):
        self.sent: list[str] = []

    def judge(self, inp, guard):
        self.sent.append(render_prompt(inp))
        return super().judge(inp, guard)


@pytest.mark.parametrize("patient", [p["patient_id"] for p in list_patients()][:12])
def test_no_identifier_reaches_the_llm_for_any_service(patient):
    """End to end: run every service for a patient and check every outgoing prompt."""
    rec = load_patient(patient)
    p = rec.patient
    secrets = {rec.patient_id, p["birthDate"]}
    for n in p.get("name", []):
        secrets.update(x for x in n.get("given", []) + [n.get("family", "")] if x)
    for a in p.get("address", []):
        secrets.update(a.get("line", []))
        secrets.update(x for x in (a.get("city"), a.get("postalCode")) if x)
    secrets.update(i["value"] for i in p.get("identifier", []) if i.get("value"))
    secrets.update(t["value"] for t in p.get("telecom", []) if t.get("value"))
    spy = SpyJudge()
    for service in SERVICES:
        review(patient, service, ON, spy)
    assert spy.sent
    blob = "\n".join(spy.sent)
    leaked = [s for s in secrets if s and s in blob]
    assert not leaked, f"PHI reached the LLM payload: {leaked}"


def _ctx_with(name_given: str, name_family: str, city: str) -> RedactionContext:
    rec = load_patient(PID)

    class R:
        patient_id = rec.patient_id
        patient = {"name": [{"given": [name_given], "family": name_family}], "address": [{"city": city}]}

    return RedactionContext.for_patient(R, ON)


def test_short_names_are_scrubbed_and_guarded():
    c = _ctx_with("Wu12", "Li437", "Boston")
    out = c.scrub("Spoke with Li about the plan; Wu agreed.")
    assert "Li " not in out and "Wu " not in out
    with pytest.raises(PHILeakError):
        c.assert_no_phi("PATIENT FACTS:\n[E2] (day -3) Note: Li called\n\nReturn the verdict as JSON.")


def test_common_word_city_does_not_erase_clinical_words_or_block_policy_text():
    c = _ctx_with("Will5", "Long88", "Reading")
    assert c.scrub("Blood pressure reading 140/90") == "Blood pressure reading 140/90"
    # policy text and the question are fixed text, not patient data: "Long" there must not block
    c.assert_no_phi(
        "POLICY CLAUSES:\n[C1] Long-term oxygen therapy will be covered...\n\nPATIENT FACTS:\n"
        "[E1] (request day) Patient age 70 years on the request date; sex male\n\nReturn the verdict as JSON."
    )
    with pytest.raises(PHILeakError):
        c.assert_no_phi("PATIENT FACTS:\n[E5] (day -1) Encounter at Reading clinic\n\nReturn the verdict as JSON.")


def test_guard_catches_phone_and_date_patterns_in_patient_facts():
    c = RedactionContext(request_date=ON)
    for leak in ("call 617-555-0100", "seen 2026-12-01", "seen 12/01/2026", "zip 02139-4307"):
        with pytest.raises(PHILeakError):
            c.assert_no_phi(f"PATIENT FACTS:\n[E1] (day -1) {leak}\n\nReturn the verdict as JSON.")
