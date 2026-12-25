# ClaimPilot: customer brief

> **Demo only.** Synthetic patients (Synthea), public CMS policies. Not for clinical or coverage decisions. Not validated, not HIPAA-certified.

## Who it is for

**Primary user:** a utilization-management (UM) nurse reviewer at a regional Medicare Advantage plan or a risk-bearing provider group. They review 30-60 prior-auth requests a day against coverage criteria, in two windows: the record (EHR export or fax) and the policy (PDF).

**Buyer:** VP of Utilization Management or Clinical Operations. Their goals are turnaround time, reviewer productivity, and passing CMS and state audits.

## The pain

- **Time.** Most of a review is reading, not judging (an assumption to confirm in discovery interviews): finding the BMI, the sleep-study result, the qualifying SpO2, and matching each to the right policy paragraph. The judgement itself is quick.
- **Deadlines.** CMS rules (CMS-0057-F, effective 2026) require Medicare Advantage plans to decide standard requests within 7 calendar days and expedited ones within 72 hours, and to publish approval and denial metrics.
- **Audit exposure.** Denials need specific, policy-grounded reasons. Inconsistent reviewers lead to overturned appeals and regulator findings. "The AI denied it" is not a defensible reason, and several plans have been sued over exactly that.

## What ClaimPilot does

For each request it checks every criterion of the applicable coverage policy and shows, **side by side**, the exact patient record and the exact policy clause behind each check. It says **"insufficient evidence"** when the record cannot settle a criterion, instead of guessing. The recommendation is *likely approve*, *needs more info*, or *likely deny*. **The nurse decides.** Overrides and denials need a written reason, and everything is in a tamper-evident audit log.

## Success metric

**Primary:** median reviewer handling time per request, target **-40%** versus a baseline measured on the same request mix, while keeping the **overturn-on-appeal rate flat or lower**.

**Guardrails, measured weekly on a labelled sample:**
- unsafe "met" rate (the system says a criterion is met when the record contradicts it): < 1%
- clause citation precision: ≥ 95%
- reviewer override rate, watched by criterion: a rising rate means drift or a bad criterion

**Current offline numbers** (39 labelled cases, see `evals/report.md`): retrieval finds a correct clause 100% of the time (recall@3). The criterion accuracy reported there comes from the offline stand-in judge, not Claude. Real-model numbers need an API key.

## Scope cuts (what this demo deliberately does not do)

- 4 Medicare NCDs only. No LCDs (CPT license), no commercial policies, no policy-version history.
- Synthetic FHIR bundles loaded from disk. No EHR integration (Epic/Cerner FHIR APIs, Da Vinci PAS/CRD/DTR), no fax or PDF OCR intake.
- No authentication or role-based access. The reviewer name is free text.
- No automatic denials, ever. Not even "auto-approve when all met", although that is a reasonable phase 2 with an audit sample.
- One judgement per criterion. No cross-criterion reasoning (for example "obesity alone is non-covered").
- English only. No member-facing letters.

## Risks and mitigations

| Risk | Mitigation in this demo | What production would need |
|---|---|---|
| **PHI sent to an LLM vendor** | Redaction layer: no demographics, ages over 89 collapsed, resource ids replaced with aliases, dates turned into offsets, free text scrubbed, plus a fail-closed guard and tests that scan every outgoing prompt | A **BAA** with the model provider (Anthropic offers BAAs for eligible API use) or a HIPAA-eligible cloud deployment; zero-data-retention settings; a de-identification review by a privacy officer. Date offsets and age are quasi-identifiers, so this is *minimum necessary*, not full de-identification |
| **Hallucinated evidence** | Citations must reference ids actually shown to the model; otherwise the verdict is downgraded to "insufficient". Faithfulness is measured | Periodic human audit sample; LLM-graded faithfulness |
| **Automation bias** (nurse rubber-stamps) | Recommendation is advisory; side-by-side evidence; override reason captured | Blind spot-checks; override-rate monitoring per reviewer; training |
| **Wrongful denial / regulatory** | No auto-deny; denials require a written reason; audit log | Compliance review against CMS-0057-F, state UM laws, and the MA rule that coverage decisions follow the individual's circumstances (CMS-4201-F); physician review for medical-necessity denials |
| **Audit integrity** | Hash-chained, append-only audit log with a verify endpoint | WORM or off-site log shipping; access logging at the infrastructure level; 10-year retention (MA record rules) |
| **Policy drift** | Clause ids are derived from document structure; NCD version stored | Policy-update pipeline with diff review; re-run evals on every policy change |
| **Data security** | Local only; SQLite/Postgres; no secrets in repo | Encryption at rest and in transit, SSO/RBAC, HITRUST/SOC 2 controls, pen test |
| **Bias / equity** | None beyond using identical criteria for everyone | Disparity monitoring of recommendations and overrides by demographic group |

## Pilot proposal (4 weeks)

1. Week 1: export 200 past decisions (with outcomes) for 2 high-volume services; map them to criteria; baseline handling time.
2. Weeks 2-3: shadow mode. Nurses review as usual while ClaimPilot runs alongside. Measure agreement, unsafe-met rate, and citation precision.
3. Week 4: assisted mode for 2 nurses. Measure time saved and override reasons. Go/no-go against the metrics above.
