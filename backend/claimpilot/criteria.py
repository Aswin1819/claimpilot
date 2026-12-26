"""Criterion checklists, one per service.

Why a curated checklist instead of asking the LLM to "read the policy and decide"?
  * Payers already work this way: utilization-management nurses review against a criteria
    checklist derived from the coverage policy.
  * A fixed checklist makes results comparable across requests and measurable in evals
    (criterion-level accuracy needs stable criterion ids).
  * The checklist says WHAT to check. Which policy clause backs each check is still found
    by retrieval at run time and cited, so new clause text flows through without code changes,
    and the eval measures whether retrieval finds the right clause. Thresholds written into a
    question do not update themselves: see CHECKLIST_WRITTEN_FOR.

Each criterion was written by reading the NCD text in data/policies/. The `policy_query`
is what we search the policy with; `evidence_query` and `keywords` are what we search the
patient's facts with. `numeric_check` is used only by the offline FakeJudge.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Criterion:
    id: str
    service: str
    title: str
    question: str
    guidance: str
    policy_query: str
    evidence_query: str
    keywords: tuple[str, ...] = ()
    numeric_check: dict | None = None
    required: bool = True


SERVICES: dict[str, dict] = {
    "cpap": {"label": "CPAP device for obstructive sleep apnea", "code": "E0601", "ncd": "240.4"},
    "home_oxygen": {"label": "Home oxygen therapy", "code": "E1390", "ncd": "240.2"},
    "bariatric_surgery": {"label": "Bariatric surgery (laparoscopic gastric bypass)", "code": "43644", "ncd": "100.1"},
    "ldct_lung_screening": {"label": "Lung cancer screening with low-dose CT", "code": "71271", "ncd": "210.14"},
}

# The policy edition each checklist below was written from (policies.policy_version). Retrieval
# picks up new clause text by itself, but the thresholds in a criterion's question ("AHI at least
# 15") are copied from the policy by a person. When the payer changes the policy, a person must
# re-read it, update the checklist and then this pin. Until then every review of that service is
# flagged "checklist outdated" (found in the policy-change scenario: version 4 lowered the AHI
# threshold, and the re-run still asked about 15).
CHECKLIST_WRITTEN_FOR: dict[str, dict] = {
    "cpap": {"version": "3", "content_sha256": "6547736f4ddb076f"},
    "home_oxygen": {"version": "2", "content_sha256": "759bd69f0c63f394"},
    "bariatric_surgery": {"version": "5", "content_sha256": "c3c11905115a09e7"},
    "ldct_lung_screening": {"version": "2", "content_sha256": "9ad2aaa32697c65f"},
}

CRITERIA: list[Criterion] = [
    # ---------------------------------------------------------------- CPAP, NCD 240.4
    Criterion(
        "cpap.adult",
        "cpap",
        "Adult patient",
        "Is the patient an adult (18 years or older)?",
        "Use the patient's age on the request date.",
        "CPAP covered when used in adult patients with OSA",
        "patient age years sex",
        ("patient age",),
        {"keywords": ["patient age"], "op": ">=", "value": 18},
    ),
    Criterion(
        "cpap.osa_dx",
        "cpap",
        "OSA diagnosed after clinical evaluation",
        "Is obstructive sleep apnea diagnosed, with a clinical evaluation documented?",
        "An active sleep apnea diagnosis counts as met, even when the record does not spell out "
        "'obstructive': a coded diagnosis is made by a clinician after evaluation. Use insufficient only "
        "when there is no sleep apnea diagnosis at all.",
        "positive diagnosis of OSA must include a clinical evaluation",
        "diagnosis sleep apnea obstructive assessment evaluation",
        ("sleep apnea",),
    ),
    Criterion(
        "cpap.sleep_test",
        "cpap",
        "Qualifying sleep test",
        "Was a qualifying sleep test performed (attended polysomnography, or a Type II, III or IV home sleep test)?",
        "A polysomnography device or home sleep apnea recording system, or a documented sleep study, counts.",
        "positive attended PSG in sleep laboratory or unattended home sleep test HST Type II III IV",
        "polysomnography home sleep apnea recording device sleep study test",
        ("polysomnography", "sleep apnea recording", "sleep study"),
    ),
    Criterion(
        "cpap.ahi",
        "cpap",
        "AHI/RDI threshold",
        "Is the AHI or RDI at least 15 events per hour, or 5-14 events per hour with documented symptoms (sleepiness, impaired cognition, mood disorder, insomnia) or hypertension, ischemic heart disease or stroke?",
        "Requires a measured AHI or RDI value. A diagnosis without the index value is not enough.",
        "AHI or RDI greater than or equal to 15 events per hour, or 5 to 14 with symptoms",
        "apnea hypopnea index AHI RDI respiratory disturbance events per hour",
        ("apnea hypopnea index", "ahi", "respiratory disturbance index"),
        {
            "keywords": ["apnea hypopnea index", "AHI", "respiratory disturbance"],
            "op": ">=",
            "value": 15,
            "refutable": False,
        },
    ),
    Criterion(
        "cpap.education",
        "cpap",
        "Beneficiary education before use",
        "Is education of the beneficiary (or caregiver) on proper CPAP use documented before use?",
        "Look for documented CPAP education or training.",
        "provider of CPAP must conduct education of the beneficiary prior to use of the device",
        "CPAP education training instruction device use",
        ("cpap education", "cpap training"),
    ),
    # ---------------------------------------------------------------- Home oxygen, NCD 240.2
    Criterion(
        "o2.hypoxemia",
        "home_oxygen",
        "Qualifying hypoxemia (Group I)",
        "Does a blood gas or oximetry test show arterial PO2 at or below 55 mm Hg or oxygen saturation at or below 88%?",
        "Use arterial PO2 or oxygen saturation results. Values above the thresholds (PO2 56+ and saturation 89%+) do not qualify under Group I.",
        "arterial PO2 at or below 55 mm Hg or arterial oxygen saturation at or below 88 percent at rest",
        "oxygen saturation arterial blood partial pressure PO2 blood gas oximetry",
        ("oxygen saturation", "partial pressure"),
        {"keywords": ["oxygen saturation", "oxygen [partial pressure]"], "op": "<=", "value": 88},
    ),
    Criterion(
        "o2.time_of_need",
        "home_oxygen",
        "Test performed at time of need",
        "Was the qualifying blood gas or oximetry test performed at the time of need (during the current illness, or within 2 days of an inpatient discharge)?",
        "Compare the test's date with the request date: a test within about 30 days of the request, during the illness that prompted it, is at the time of need; an old test is not.",
        "qualifying arterial blood gas or oximetry studies must be performed at the time of need",
        "oxygen saturation arterial blood gas test inpatient encounter discharge",
        ("oxygen saturation", "partial pressure"),
    ),
    Criterion(
        "o2.condition",
        "home_oxygen",
        "Acute or chronic condition causing hypoxemia",
        "Is an acute or chronic condition documented that causes hypoxemia and that oxygen can relieve (e.g. COPD, emphysema, pneumonia, COVID-19, respiratory failure, heart failure)?",
        "Count only an active diagnosis, or one resolved at most 30 days before the request, of COPD, "
        "emphysema, pneumonia, COVID-19, respiratory failure, hypoxemia or heart failure. Other heart "
        "conditions (for example ischemic heart disease) do not count on their own, and neither does a "
        "diagnosis resolved more than 30 days earlier.",
        "oxygen covered in the home for acute or chronic conditions when the patient exhibits hypoxemia",
        "diagnosis COPD emphysema pneumonia COVID-19 coronavirus disease respiratory failure hypoxemia heart failure",
        (
            "copd",
            "emphysema",
            "pneumonia",
            "covid",
            "coronavirus 2 (disorder)",
            "respiratory failure",
            "hypoxemia",
            "heart failure",
            "obstructive bronchitis",
        ),
    ),
    # ---------------------------------------------------------------- Bariatric surgery, NCD 100.1
    Criterion(
        "bar.bmi",
        "bariatric_surgery",
        "BMI of 35 or more",
        "Is the patient's most recent body-mass index 35 kg/m2 or higher?",
        "Use the most recent BMI measurement before the request.",
        "body-mass index BMI greater than or equal to 35",
        "body mass index BMI ratio kg/m2",
        ("body mass index",),
        {"keywords": ["body mass index (bmi) [ratio]"], "op": ">=", "value": 35},
    ),
    Criterion(
        "bar.comorbidity",
        "bariatric_surgery",
        "Obesity-related co-morbidity",
        "Does the patient have at least one co-morbidity related to obesity (e.g. type 2 diabetes, hypertension, obstructive sleep apnea, hyperlipidemia)?",
        "Type 2 diabetes is explicitly a co-morbidity under this NCD. Look for active diagnoses.",
        "at least one co-morbidity related to obesity; type 2 diabetes mellitus is a co-morbidity",
        "diagnosis diabetes mellitus type 2 hypertension sleep apnea hyperlipidemia",
        ("diabetes mellitus type 2", "hypertension", "sleep apnea", "hyperlipidemia"),
    ),
    Criterion(
        "bar.prior_tx",
        "bariatric_surgery",
        "Prior unsuccessful medical treatment for obesity",
        "Has the patient previously been unsuccessful with medical treatment for obesity (e.g. a supervised weight management program or weight-reduction regimen)?",
        "Look for weight management programs, weight-reduction or calorie-restricted diet plans. Lifestyle advice for other conditions alone is weaker evidence.",
        "previously unsuccessful with medical treatment for obesity",
        "care plan weight management program weight reduction regimen calorie restricted diet",
        ("weight management", "weight reduction", "calorie restricted"),
    ),
    # ---------------------------------------------------------------- LDCT lung screening, NCD 210.14
    Criterion(
        "ldct.age",
        "ldct_lung_screening",
        "Age 50-77",
        "Is the patient between 50 and 77 years old?",
        "Use the patient's age on the request date.",
        "beneficiary eligibility age 50 - 77 years",
        "patient age years",
        ("patient age",),
        {"keywords": ["patient age"], "op": "between", "value": [50, 77]},
    ),
    Criterion(
        "ldct.asymptomatic",
        "ldct_lung_screening",
        "Asymptomatic for lung cancer",
        "Is the patient free of signs or symptoms of lung cancer?",
        "A lung cancer diagnosis or suspected lung cancer refutes this. Absence of findings alone is not positive documentation of being asymptomatic.",
        "asymptomatic no signs or symptoms of lung cancer",
        "lung cancer suspected neoplasm cough hemoptysis weight loss",
        ("asymptomatic",),
    ),
    Criterion(
        "ldct.pack_years",
        "ldct_lung_screening",
        "20+ pack-year smoking history",
        "Does the patient have a tobacco smoking history of at least 20 pack-years?",
        "Requires a documented pack-year count. A never-smoker refutes this.",
        "tobacco smoking history of at least 20 pack-years",
        "tobacco smoking status pack-years cigarettes",
        ("pack-year", "pack year"),
        {"keywords": ["pack-year", "pack year"], "op": ">=", "value": 20, "refutable": False},
    ),
    Criterion(
        "ldct.smoking_status",
        "ldct_lung_screening",
        "Current smoker or quit within 15 years",
        "Is the patient a current smoker, or a former smoker who quit within the last 15 years?",
        "A never-smoker refutes this. 'Ex-smoker' without a quit date cannot confirm the 15-year window.",
        "current smoker or one who has quit smoking within the last 15 years",
        "tobacco smoking status smoker ex-smoker never smoked quit",
        ("smokes tobacco daily", "current smoker"),
    ),
    Criterion(
        "ldct.sdm_visit",
        "ldct_lung_screening",
        "Counseling and shared decision-making visit",
        "Is a lung cancer screening counseling and shared decision-making visit documented?",
        "Look for an encounter or procedure for lung cancer screening counseling / shared decision-making.",
        "counseling and shared decision-making visit before first lung cancer LDCT screening",
        "lung cancer screening counseling shared decision making visit",
        ("shared decision", "lung cancer screening counsel"),
    ),
]


def criteria_for(service: str) -> list[Criterion]:
    return [c for c in CRITERIA if c.service == service]


def criterion(cid: str) -> Criterion:
    return next(c for c in CRITERIA if c.id == cid)
