# ClaimPilot eval report

_Generated 2026-12-25T09:05:51 by `evals/run_evals.py`._

**Judge: `fake:heuristic-v1`**  
> This full run used the offline **fake heuristic judge**. Its numbers measure the pipeline (retrieval, redaction, citation plumbing, aggregation) with a keyword/threshold stand-in for the model. They are **not** a measure of Claude's accuracy. Real-Claude numbers on a 12-case subset are in [report_real_claude.md](report_real_claude.md) (`python evals/run_evals.py --judge claude_code --subset`, 44 calls).

Retrieval: embedder `BAAI/bge-small-en-v1.5`, reranker `Xenova/ms-marco-MiniLM-L-6-v2`. 39 cases, 151 criterion checks, 108.5 s.

## Headline metrics

| Metric | Value | What it means |
|---|---|---|
| Criterion accuracy | 92.1% | status (met / not met / insufficient) matches the gold label |
| Recommendation accuracy | 89.7% | case-level approve / more info / deny matches |
| Unsafe 'met' rate | 2.0% | said met where the record contradicts the criterion |
| Unsafe approvals | 3 | cases recommended 'likely approve' whose gold answer is 'likely deny' |
| Clause citation precision | 95.7% | decided criteria citing a correct policy clause |
| Evidence citation precision | 85.1% | decided criteria citing a correct patient record |
| Clause recall@3 (retrieval) | 100.0% | a correct clause is among the 3 retrieved |
| Faithfulness | 100.0% | all cited ids real AND every number in the rationale is in the cited sources |
| Abstention rate | 53.6% | answered 'insufficient' (gold rate: 51.7%) |
| Abstention precision / recall | 92.6% / 96.2% | abstained when it should / caught the gaps |
| Citation downgrades | 0 | met/not-met verdicts forced to 'insufficient' for missing citations |

## Confusion (rows = gold, columns = predicted)

| gold \ pred | met | not_met | insufficient |
|---|---|---|---|
| met | 51 | 0 | 0 |
| not_met | 3 | 13 | 6 |
| insufficient | 3 | 0 | 75 |

Recommendation confusion (gold -> predicted counts): `{"likely_approve": {"likely_approve": 7}, "likely_deny": {"likely_approve": 3, "likely_deny": 13, "needs_more_info": 1}, "needs_more_info": {"needs_more_info": 15}}`

## Per criterion

| Criterion | n | accuracy | clause recall@3 | gold labels | predicted |
|---|---|---|---|---|---|
| bar.bmi | 9 | 100.0% | 100.0% | {'met': 1, 'not_met': 8} | {'met': 1, 'not_met': 8} |
| bar.comorbidity | 9 | 100.0% | 100.0% | {'met': 5, 'insufficient': 4} | {'met': 5, 'insufficient': 4} |
| bar.prior_tx | 9 | 100.0% | 100.0% | {'insufficient': 9} | {'insufficient': 9} |
| cpap.adult | 8 | 100.0% | 100.0% | {'met': 8} | {'met': 8} |
| cpap.ahi | 8 | 100.0% | 100.0% | {'insufficient': 8} | {'insufficient': 8} |
| cpap.education | 8 | 100.0% | 100.0% | {'insufficient': 8} | {'insufficient': 8} |
| cpap.osa_dx | 8 | 100.0% | 100.0% | {'met': 2, 'insufficient': 6} | {'met': 2, 'insufficient': 6} |
| cpap.sleep_test | 8 | 100.0% | 100.0% | {'insufficient': 7, 'met': 1} | {'insufficient': 7, 'met': 1} |
| ldct.age | 9 | 100.0% | 100.0% | {'met': 7, 'not_met': 2} | {'met': 7, 'not_met': 2} |
| ldct.asymptomatic | 9 | 100.0% | 100.0% | {'insufficient': 9} | {'insufficient': 9} |
| ldct.pack_years | 9 | 66.7% | 100.0% | {'insufficient': 6, 'not_met': 3} | {'insufficient': 9} |
| ldct.sdm_visit | 9 | 100.0% | 100.0% | {'insufficient': 9} | {'insufficient': 9} |
| ldct.smoking_status | 9 | 66.7% | 100.0% | {'insufficient': 6, 'not_met': 3} | {'insufficient': 9} |
| o2.condition | 13 | 76.9% | 100.0% | {'met': 7, 'insufficient': 6} | {'met': 10, 'insufficient': 3} |
| o2.hypoxemia | 13 | 100.0% | 100.0% | {'met': 10, 'not_met': 3} | {'met': 10, 'not_met': 3} |
| o2.time_of_need | 13 | 76.9% | 100.0% | {'met': 10, 'not_met': 3} | {'met': 13} |

## Retrieval ablation (same judge, same cases)

| Embedder | Reranker | Clause recall@3 | Clause citation precision | Criterion accuracy | Seconds |
|---|---|---|---|---|---|
| hash-ngram-512 | none | 100.0% | 98.6% | 92.1% | 3.7 |
| BAAI/bge-small-en-v1.5 | none | 100.0% | 98.6% | 92.1% | 63.9 |
| BAAI/bge-small-en-v1.5 | Xenova/ms-marco-MiniLM-L-6-v2 | 100.0% | 95.7% | 92.1% | 90.5 |

Reranker rows fuse the cross-encoder's order with the hybrid order (RRF). When the cross-encoder overrode the order instead, clause recall@3 dropped to 94.7% (see DECISIONS.md D7). With 17-36 clauses per policy, recall saturates; expect bigger differences on larger corpora.

## Errors to read

- case-016 `o2.time_of_need`: gold **not_met**, predicted **met**
- case-016 `o2.condition`: gold **insufficient**, predicted **met**
- case-017 `o2.time_of_need`: gold **not_met**, predicted **met**
- case-017 `o2.condition`: gold **insufficient**, predicted **met**
- case-018 `o2.time_of_need`: gold **not_met**, predicted **met**
- case-018 `o2.condition`: gold **insufficient**, predicted **met**
- case-037 `ldct.pack_years`: gold **not_met**, predicted **insufficient**
- case-037 `ldct.smoking_status`: gold **not_met**, predicted **insufficient**
- case-038 `ldct.pack_years`: gold **not_met**, predicted **insufficient**
- case-038 `ldct.smoking_status`: gold **not_met**, predicted **insufficient**
- case-039 `ldct.pack_years`: gold **not_met**, predicted **insufficient**
- case-039 `ldct.smoking_status`: gold **not_met**, predicted **insufficient**

## How to read this

- Labels come from explicit rules over the full structured FHIR record (`evals/build_cases.py`, rules in `evals/LABELS.md`). Most 'insufficient' labels are real gaps in Synthea data (no AHI values, no pack-years, no SDM visits), which is also what real prior-auth packets often lack.
- 39 cases is a small set: one flipped criterion moves accuracy by ~0.7 points. Treat differences under ~3 points as noise.
- The CI gate (`evals/thresholds.json`) runs the fake judge, so it catches pipeline regressions (retrieval, citations, redaction) without API cost.
