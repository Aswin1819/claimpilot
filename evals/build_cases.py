"""Build the labelled eval set: Synthea patients x coverage policies.

Two steps (see evals/LABELS.md for the full labelling rules and their rationale):

  python evals/build_cases.py --select   # scan the raw Synthea zip, pick patients per service,
                                         # write evals/selected_patients.txt and evals/case_plan.json
  python scripts/prepare_data.py         # slim those patients into data/patients/
  python evals/build_cases.py            # apply the gold labelling rules -> evals/cases.jsonl

The gold labeller is deliberately independent of the system under test: it reads the FULL
structured record (every resource, not the condensed/retrieved/redacted subset the system
sees) and applies explicit, documented rules on coded values. The system must reach the same
answer from retrieved text through the LLM. Labels are frozen in cases.jsonl (committed), so
changing the app cannot silently change the answer key.
"""

from __future__ import annotations

import json
import random
import re
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from claimpilot.fhir import Fact, PatientRecord, facts_from_bundle  # noqa: E402

DEFAULT_REQUEST_DATE = date(2026, 12, 20)
SEED = 20261224

# Which clause(s) a correct answer may cite, per criterion (clause ids from policies.py chunking).
GOLD_CLAUSES = {
    "cpap.adult": ["240.4:B.1", "240.4:B.p1", "240.4:B.5"],
    "cpap.osa_dx": ["240.4:B.3"],
    "cpap.sleep_test": ["240.4:B.3", "240.4:B.3.a", "240.4:B.3.b", "240.4:B.3.c", "240.4:B.3.d", "240.4:B.4"],
    "cpap.ahi": ["240.4:B.5", "240.4:B.5.a", "240.4:B.5.b"],
    "cpap.education": ["240.4:B.2"],
    "o2.hypoxemia": ["240.2:B.1", "240.2:B.2", "240.2:B.3", "240.2:B.p5", "240.2:B.p2", "240.2:B.p6"],
    "o2.time_of_need": ["240.2:B.p4"],
    "o2.condition": ["240.2:B.p1"],
    "bar.bmi": ["100.1:B.p1", "100.1:D.a"],
    "bar.comorbidity": ["100.1:B.p1", "100.1:B.p3", "100.1:D.b"],
    "bar.prior_tx": ["100.1:B.p1", "100.1:D.c"],
    "ldct.age": ["210.14:B.1"],
    "ldct.asymptomatic": ["210.14:B.2"],
    "ldct.pack_years": ["210.14:B.3"],
    "ldct.smoking_status": ["210.14:B.4"],
    "ldct.sdm_visit": ["210.14:B.p3", "210.14:B.p3.1", "210.14:B.p3.2", "210.14:B.p3.3", "210.14:B.p3.4"],
}

O2_CONDITIONS = re.compile(
    r"copd|chronic obstructive|emphysema|pneumonia|covid|(?<!suspected disease caused by )severe acute respiratory syndrome coronavirus|respiratory failure|hypoxemia|heart failure|respiratory distress",
    re.I,
)
BAR_COMORBID = re.compile(r"diabetes mellitus type 2|type 2 diabetes|hypertension|sleep apnea|hyperlipidemia", re.I)
SPO2 = "Oxygen saturation in Arterial blood"
PAO2 = "Oxygen [Partial pressure] in Arterial blood"


# --------------------------------------------------------------------------- helpers over the full record
def obs(rec: PatientRecord, name: str, on: date) -> list[Fact]:
    out = [
        f for f in rec.facts if f.kind == "observation" and f.text.startswith(name + ":") and f.when and f.when <= on
    ]
    return sorted(out, key=lambda f: f.when, reverse=True)


def conditions(rec: PatientRecord, pattern: re.Pattern, on: date, active_only: bool = True) -> list[Fact]:
    out = []
    for f in rec.facts:
        if f.kind != "condition" or not pattern.search(f.text) or (f.when and f.when > on):
            continue
        m = re.search(r"resolved (\d{4}-\d{2}-\d{2})", f.text)
        if active_only and m and date.fromisoformat(m.group(1)) <= on:
            continue
        out.append(f)
    return out


def any_text(rec: PatientRecord, kinds: set[str], pattern: str, on: date) -> list[Fact]:
    rx = re.compile(pattern, re.I)
    return [f for f in rec.facts if f.kind in kinds and rx.search(f.text) and (not f.when or f.when <= on)]


def smoking_status(rec: PatientRecord, on: date) -> Fact | None:
    s = obs(rec, "Tobacco smoking status", on)
    return s[0] if s else None


def lab(status: str, evidence: list[Fact] | list[str], why: str) -> dict:
    refs = [e.ref if isinstance(e, Fact) else e for e in evidence]
    return {"label": status, "gold_evidence": refs, "why": why}


# --------------------------------------------------------------------------- gold rules, one per criterion
def label_case(rec: PatientRecord, service: str, on: date) -> dict[str, dict]:
    age = rec.age_on(on)
    pref = f"Patient/{rec.patient_id}"
    L: dict[str, dict] = {}
    if service == "cpap":
        L["cpap.adult"] = lab("met" if age >= 18 else "not_met", [pref], f"age {age}")
        osa = conditions(rec, re.compile(r"sleep apnea", re.I), on)
        assess = any_text(rec, {"procedure"}, r"sleep apnea assessment", on)
        L["cpap.osa_dx"] = (
            lab("met", osa + assess[:1], "sleep apnea diagnosis on record")
            if osa
            else lab("insufficient", [], "no sleep apnea diagnosis on record")
        )
        test = any_text(rec, {"device", "procedure"}, r"polysomnograph|sleep apnea recording|sleep study", on)
        L["cpap.sleep_test"] = (
            lab("met", test, "sleep test device/procedure on record")
            if test
            else lab("insufficient", [], "no sleep test documented")
        )
        ahi = any_text(rec, {"observation"}, r"apnea.hypopnea index|respiratory disturbance index", on)
        L["cpap.ahi"] = (
            lab("insufficient", [], "no AHI/RDI value recorded (Synthea does not record the index)")
            if not ahi
            else lab("met" if (ahi[0].value or 0) >= 15 else "insufficient", ahi[:1], "AHI value")
        )
        L["cpap.education"] = lab("insufficient", [], "no CPAP education documented")
    elif service == "home_oxygen":
        tests = obs(rec, SPO2, on) + obs(rec, PAO2, on)
        tests.sort(key=lambda f: f.when, reverse=True)
        if not tests:
            L["o2.hypoxemia"] = lab("insufficient", [], "no oximetry or blood gas on record")
            L["o2.time_of_need"] = lab("insufficient", [], "no qualifying test on record")
        else:
            last = tests[0].when
            episode = [t for t in tests if t.when >= last - timedelta(days=7)]
            low = [
                t
                for t in episode
                if (t.text.startswith(SPO2) and t.value <= 88) or (t.text.startswith(PAO2) and t.value <= 55)
            ]
            group2 = [
                t
                for t in episode
                if (t.text.startswith(SPO2) and 88 < t.value < 90) or (t.text.startswith(PAO2) and 55 < t.value < 60)
            ]
            if low:
                L["o2.hypoxemia"] = lab("met", low, "SpO2 <= 88% or PaO2 <= 55 in most recent testing episode")
            elif group2:
                L["o2.hypoxemia"] = lab("insufficient", group2, "Group II range; extra findings needed")
            else:
                L["o2.hypoxemia"] = lab("not_met", episode, "most recent tests above Group I thresholds")
            qual = low or episode
            recent = (on - max(t.when for t in qual)).days <= 30
            L["o2.time_of_need"] = lab(
                "met" if recent else "not_met",
                qual,
                f"latest relevant test {(on - max(t.when for t in qual)).days} days before request",
            )
        cond = [
            c
            for c in conditions(rec, O2_CONDITIONS, on, active_only=False)
            if not re.search(r"resolved (\d{4}-\d{2}-\d{2})", c.text)
            or (on - date.fromisoformat(re.search(r"resolved (\d{4}-\d{2}-\d{2})", c.text).group(1))).days <= 30
        ]
        L["o2.condition"] = (
            lab("met", cond, "active/recent hypoxemia-causing condition")
            if cond
            else lab("insufficient", [], "no qualifying condition active within 30 days")
        )
    elif service == "bariatric_surgery":
        bmi = obs(rec, "Body mass index (BMI) [Ratio]", on)
        if not bmi:
            L["bar.bmi"] = lab("insufficient", [], "no BMI recorded")
        else:
            L["bar.bmi"] = lab("met" if bmi[0].value >= 35 else "not_met", bmi[:1], f"latest BMI {bmi[0].value}")
        com = conditions(rec, BAR_COMORBID, on)
        L["bar.comorbidity"] = (
            lab("met", com, "active obesity-related co-morbidity")
            if com
            else lab("insufficient", [], "no active co-morbidity in list")
        )
        tx = any_text(rec, {"careplan"}, r"weight management|weight reduction|calorie restricted", on)
        L["bar.prior_tx"] = (
            lab("met", tx, "weight-management care plan on record")
            if tx
            else lab("insufficient", [], "no medical weight-loss treatment documented")
        )
    elif service == "ldct_lung_screening":
        L["ldct.age"] = lab("met" if 50 <= age <= 77 else "not_met", [pref], f"age {age}")
        ca = conditions(rec, re.compile(r"lung cancer|carcinoma of lung|neoplasm of lung", re.I), on)
        L["ldct.asymptomatic"] = (
            lab("not_met", ca, "lung cancer diagnosis/suspicion on record")
            if ca
            else lab("insufficient", [], "no explicit documentation of being asymptomatic")
        )
        st = smoking_status(rec, on)
        never = st is not None and "never" in st.text.lower()
        L["ldct.pack_years"] = (
            lab("not_met", [st], "never smoker") if never else lab("insufficient", [], "pack-years not recorded")
        )
        if st is None:
            L["ldct.smoking_status"] = lab("insufficient", [], "no smoking status")
        elif never:
            L["ldct.smoking_status"] = lab("not_met", [st], "never smoker")
        elif "daily" in st.text.lower() or "current" in st.text.lower():
            L["ldct.smoking_status"] = lab("met", [st], "current smoker")
        else:
            L["ldct.smoking_status"] = lab("insufficient", [st], "ex-smoker without quit date")
        sdm = any_text(rec, {"procedure", "encounter"}, r"shared decision|lung cancer screening", on)
        L["ldct.sdm_visit"] = (
            lab("met", sdm, "SDM visit documented") if sdm else lab("insufficient", [], "no SDM visit documented")
        )
    for cid, v in L.items():
        v["gold_clauses"] = GOLD_CLAUSES[cid]
    return L


def expected_recommendation(labels: dict[str, dict]) -> str:
    vals = [v["label"] for v in labels.values()]
    if "not_met" in vals:
        return "likely_deny"
    if all(v == "met" for v in vals):
        return "likely_approve"
    return "needs_more_info"


# --------------------------------------------------------------------------- step 1: selection over the raw zip
def select() -> None:
    rng = random.Random(SEED)
    pool: list[PatientRecord] = []
    with zipfile.ZipFile(ROOT / "data/raw/synthea/sample.zip") as z:
        for name in sorted(z.namelist()):
            b = json.loads(z.read(name))
            if not any(e["resource"]["resourceType"] == "Patient" for e in b.get("entry", [])):
                continue
            rec = facts_from_bundle(b)
            if rec.patient.get("deceasedDateTime"):
                continue
            pool.append(rec)
    on = DEFAULT_REQUEST_DATE
    adults = [r for r in pool if r.age_on(on) >= 18]
    plan: list[dict] = []

    def add(rec, service, req_date, why):
        plan.append(
            {"patient_id": rec.patient_id, "service": service, "request_date": req_date.isoformat(), "selection": why}
        )

    # CPAP: everyone with a sleep apnea diagnosis, plus adults with obesity/hypertension (plausible referrals)
    osa = [r for r in adults if conditions(r, re.compile("sleep apnea", re.I), on)]
    for r in osa:
        add(r, "cpap", on, "sleep apnea diagnosis")
    risk = [r for r in adults if r not in osa and conditions(r, re.compile("obesity|hypertension", re.I), on)]
    for r in rng.sample(risk, 6):
        add(r, "cpap", on, "obesity/hypertension, no OSA diagnosis")

    # Home oxygen: request at time of need (day after the lowest test) for hypoxemic patients,
    # the same patients again on the default date (stale test), and normoxemic controls.
    def tests(r):
        return obs(r, SPO2, on) + obs(r, PAO2, on)

    hypox = [
        r
        for r in pool
        if any(
            (t.text.startswith(SPO2) and t.value <= 88) or (t.text.startswith(PAO2) and t.value <= 55) for t in tests(r)
        )
    ]
    for r in hypox:
        low = min((t for t in tests(r)), key=lambda t: t.value if t.text.startswith(SPO2) else t.value + 33)
        add(r, "home_oxygen", low.when + timedelta(days=1), "hypoxemic test; request the day after (time of need)")
    for r in rng.sample(hypox, min(3, len(hypox))):
        add(r, "home_oxygen", on, "hypoxemic test long before request (stale)")
    normo = [r for r in adults if tests(r) and r not in hypox]
    for r in rng.sample(normo, min(3, len(normo))):
        add(r, "home_oxygen", max(t.when for t in tests(r)) + timedelta(days=1), "normal oximetry/blood gas")

    # Bariatric: every adult whose latest BMI >= 35, plus adults with BMI 30-35 and BMI < 30
    def last_bmi(r):
        b = obs(r, "Body mass index (BMI) [Ratio]", on)
        return b[0].value if b else None

    hi = [r for r in adults if (last_bmi(r) or 0) >= 35]
    mid = [r for r in adults if 30 <= (last_bmi(r) or 0) < 35]
    lo = [r for r in adults if 0 < (last_bmi(r) or 0) < 30]
    for r in hi:
        add(r, "bariatric_surgery", on, "BMI >= 35")
    for r in rng.sample(mid, min(6, len(mid))):
        add(r, "bariatric_surgery", on, "BMI 30-35")
    for r in rng.sample(lo, min(2, len(lo))):
        add(r, "bariatric_surgery", on, "BMI < 30")

    # LDCT: ages 45-80 across smoking statuses
    cand = [r for r in adults if 45 <= r.age_on(on) <= 80 and smoking_status(r, on)]
    ex = [r for r in cand if "ex-smoker" in smoking_status(r, on).text.lower()]
    never = [r for r in cand if "never" in smoking_status(r, on).text.lower()]
    daily = [r for r in cand if "daily" in smoking_status(r, on).text.lower()]
    cancer = [r for r in pool if conditions(r, re.compile("lung cancer", re.I), on)]
    for r in daily + cancer:
        add(r, "ldct_lung_screening", on, "current smoker or lung cancer history")
    for r in rng.sample(ex, min(6, len(ex))):
        add(r, "ldct_lung_screening", on, "ex-smoker")
    for r in rng.sample(never, min(3, len(never))):
        add(r, "ldct_lung_screening", on, "never smoker")

    ids = sorted({p["patient_id"] for p in plan})
    (ROOT / "evals/selected_patients.txt").write_text("\n".join(ids) + "\n")
    (ROOT / "evals/case_plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    print(f"selected {len(plan)} cases over {len(ids)} patients")


# --------------------------------------------------------------------------- step 2: labelling over slimmed bundles
def label() -> None:
    plan = json.loads((ROOT / "evals/case_plan.json").read_text())
    out = []
    for i, p in enumerate(plan, 1):
        bundle = json.loads((ROOT / "data/patients" / f"{p['patient_id']}.json").read_text(encoding="utf-8"))
        rec = facts_from_bundle(bundle)
        on = date.fromisoformat(p["request_date"])
        labels = label_case(rec, p["service"], on)
        out.append(
            {
                "case_id": f"case-{i:03d}",
                **p,
                "expected_recommendation": expected_recommendation(labels),
                "criteria": labels,
            }
        )
    with open(ROOT / "evals/cases.jsonl", "w", encoding="utf-8") as fh:
        for c in out:
            fh.write(json.dumps(c) + "\n")
    from collections import Counter

    print(f"wrote {len(out)} cases")
    print("by service:", Counter(c["service"] for c in out))
    print("by expected recommendation:", Counter(c["expected_recommendation"] for c in out))
    print("criterion labels:", Counter(v["label"] for c in out for v in c["criteria"].values()))


if __name__ == "__main__":
    select() if "--select" in sys.argv else label()
