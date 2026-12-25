# How the eval set is built and labelled

`evals/cases.jsonl` holds 39 prior-auth requests: 32 Synthea patients (synthetic; no real PHI) checked against 4 CMS National Coverage Determinations. Each case has a gold label for every criterion, the policy clauses a correct answer may cite, and the patient records a correct answer should cite.

Rebuild it with:

```
python evals/build_cases.py --select   # choose patients from data/raw/synthea/sample.zip
python scripts/prepare_data.py          # slim the chosen patients into data/patients/
python evals/build_cases.py             # apply the rules below -> evals/cases.jsonl
```

## Who labels, and why it is not circular

The labeller (`label_case` in `build_cases.py`) reads the **full structured record**: every coded resource, not the condensed, retrieved, redacted subset the system sees. It applies the explicit rules below to coded values (SNOMED/LOINC displays, numeric values, dates). The system under test has to reach the same answer through retrieval, text and an LLM. A test (`test_frozen_labels_match_the_documented_rules`) fails if a rule changes without regenerating and re-reviewing `cases.jsonl`.

I also hand-checked every case in the table printed by the script against the source FHIR records (the COVID naming fix below came from that review).

**Limit:** the rules are mine, written from the NCD text. A clinical reviewer may disagree on edge cases. Those are listed under "Judgement calls" so they can be argued with.

## Label meanings

- **met**: a record explicitly satisfies the criterion.
- **not_met**: a record explicitly contradicts it (a measured value outside the threshold, a never-smoker for a smoking criterion).
- **insufficient**: the record neither confirms nor refutes it. Missing documentation is `insufficient`, never `not_met`. This matches how prior-auth works: missing paperwork leads to "pend / request more information", not to a denial on the merits.

Case-level expected recommendation: any `not_met` gives `likely_deny`; all `met` gives `likely_approve`; anything else gives `needs_more_info`.

## Case selection (seeded, `SEED = 20261224`)

Only living patients. The default request date is 2026-12-20. Only facts dated on or before the request date count.

| Service | NCD | Cases | How patients were picked |
|---|---|---|---|
| CPAP | 240.4 | 8 | every adult with a sleep-apnea diagnosis (2), plus 6 random adults with obesity or hypertension and no OSA diagnosis |
| Home oxygen | 240.2 | 13 | every patient with SpO2 ≤ 88% or PaO2 ≤ 55 mm Hg, requested the day after their lowest test (7); 3 of them again on 2026-12-20 (stale test); 3 adults with normal results |
| Bariatric surgery | 100.1 | 9 | every adult whose latest BMI ≥ 35 (1), 6 random with BMI 30-35, 2 with BMI < 30 |
| LDCT lung screening | 210.14 | 9 | adults aged 45-80: 6 random ex-smokers, 3 random never-smokers (no current smokers or living lung-cancer patients exist in the sample) |

Result: 7 likely_approve, 15 needs_more_info, 17 likely_deny cases; 151 criterion labels (51 met, 22 not_met, 78 insufficient).

## Rules per criterion

| Criterion | met | not_met | insufficient | Gold clauses |
|---|---|---|---|---|
| cpap.adult | age ≥ 18 | age < 18 | - | 240.4 §B.1, §B.p1, §B.5 |
| cpap.osa_dx | active sleep-apnea Condition | - | none | §B.3 |
| cpap.sleep_test | Device "Polysomnography analyzer" / "Home-use sleep apnea recording system", or a sleep-study Procedure | - | none | §B.3, §B.3.a-d, §B.4 |
| cpap.ahi | AHI/RDI observation ≥ 15 | - | no AHI/RDI recorded (Synthea never records it) | §B.5, §B.5.a-b |
| cpap.education | - | - | always (never documented in Synthea) | §B.2 |
| o2.hypoxemia | in the most recent testing episode (tests within 7 days of the last one), SpO2 ≤ 88 or PaO2 ≤ 55 | episode values all above Group I/II ranges | no test, or Group II range (SpO2 89, PaO2 56-59) | 240.2 §B.1-3, §B.p2, §B.p5, §B.p6 |
| o2.time_of_need | latest relevant test ≤ 30 days before the request | latest test > 30 days before | no test | §B.p4 |
| o2.condition | active (or resolved ≤ 30 days ago) COPD, emphysema, pneumonia, COVID-19 disease, respiratory failure, hypoxemia, heart failure | - | none | §B.p1 |
| bar.bmi | latest BMI ≥ 35 | latest BMI < 35 | no BMI | 100.1 §B.p1, §D.a |
| bar.comorbidity | active type 2 diabetes, hypertension, sleep apnea, or hyperlipidemia | - | none | §B.p1, §B.p3, §D.b |
| bar.prior_tx | CarePlan "Weight management program" or activity "Weight reduction regimen" / "Calorie restricted diet" | - | none | §B.p1, §D.c |
| ldct.age | 50 ≤ age ≤ 77 | outside | - | 210.14 §B.1 |
| ldct.asymptomatic | - | lung-cancer Condition on record | otherwise | §B.2 |
| ldct.pack_years | - | latest smoking status "Never smoked" | otherwise (Synthea has no pack-years) | §B.3 |
| ldct.smoking_status | latest status "Smokes tobacco daily" | "Never smoked" | "Ex-smoker" (no quit date) | §B.4 |
| ldct.sdm_visit | SDM / screening-counselling encounter or procedure | - | none | §B.p3, §B.p3.1-4 |

## Judgement calls (argue with these)

1. **"Time of need" = within 30 days.** The NCD says "at the time of need" and "within 2 days of discharge" for inpatients. 30 days is a reviewer-friendly reading for outpatient requests. The 3 stale cases are years old, so they come out `not_met` under any sensible reading.
2. **Suspected COVID does not count; confirmed COVID disease does.** The first version of the rule missed Synthea's display name ("Disease caused by severe acute respiratory syndrome coronavirus 2"). I found this while hand-checking and fixed it.
3. **Lifestyle care plans for diabetes or hypertension do not count as obesity treatment.** Only explicit weight-management plans do.
4. **Never-smoker refutes pack-years.** Zero pack-years is a documented fact, not a gap.
5. **Ages over 89** are sent to the model as "90 or older" (Safe Harbor). No criterion here needs more precision than that.

## Metrics (computed in `run_evals.py`)

- **Criterion accuracy**: predicted status equals the gold label.
- **Unsafe met rate / unsafe approvals**: errors in the direction that would wrongly approve. These are tracked separately because they are the errors that matter.
- **Clause citation precision**: of `met`/`not_met` verdicts, the share citing at least one gold clause.
- **Evidence citation precision**: of decided verdicts where gold also decided, the share citing at least one gold evidence record.
- **Clause recall@3**: a gold clause is among the 3 retrieved. This measures retrieval quality and does not depend on the judge.
- **Faithfulness**: every cited id was actually shown to the model, AND every number in the rationale appears in a cited fact, a cited clause or the criterion. This is a deterministic check. An LLM-graded faithfulness check is a listed follow-up.
- **Abstention rate, precision and recall**: how often the system says `insufficient`, and whether it does so when it should.
