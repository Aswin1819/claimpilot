# Real-model eval subset: claude_code:opus

Run at 2026-12-25T08:51:09. Subset: `evals/subset_real.json` (12 cases, 44 model calls). Retrieval: BAAI/bge-small-en-v1.5 + Xenova/ms-marco-MiniLM-L-6-v2. Re-scored without new calls at 2026-12-25T09:02:53.

**Real Claude** numbers are in the `claude_code:opus` column. The `fake:heuristic-v1` column is the offline heuristic on the same cases, for comparison. With this few cases, one flipped answer moves accuracy by several points.

| Metric | claude_code:opus (real Claude) | fake:heuristic-v1 (offline) |
|---|---|---|
| criterion_accuracy | 95.5% | 86.4% |
| recommendation_accuracy | 100.0% | 75.0% |
| unsafe_approvals | 0 | 2 |
| unsafe_met_rate | 0.0% | 4.5% |
| clause_citation_precision | 100.0% | 95.7% |
| evidence_citation_precision | 100.0% | 85.7% |
| clause_recall_at_k | 100.0% | 100.0% |
| faithfulness | 97.7% | 100.0% |
| abstention_precision | 95.2% | 90.5% |
| abstention_recall | 95.2% | 90.5% |
| citation_downgrades | 0 | 0 |
| llm_calls | 44 | n/a |
| seconds | 340 s | 49 s |

## Per-criterion disagreements with the gold labels (real Claude)

| Case | Criterion | Gold | Claude |
|---|---|---|---|
| case-001 | cpap.osa_dx | met | insufficient |
| case-019 | o2.condition | insufficient | met |

### Follow-up (2026-12-25): both disagreements traced to the prompt guidance

Both misses came from the criterion guidance in `backend/claimpilot/criteria.py`, which said something different from the frozen label rules in `LABELS.md`. Retrieval had found the right facts and clauses both times.

- `cpap.osa_dx`: the guidance asked for "a sleep apnea diagnosis and a clinical sleep assessment". The rule accepts any active sleep-apnea Condition. The guidance now says a coded sleep apnea diagnosis counts even without the word "obstructive".
- `o2.condition`: the guidance said "respiratory or cardiac condition". The rule lists COPD, emphysema, pneumonia, COVID-19, respiratory failure, hypoxemia and heart failure, active or resolved within 30 days. The guidance now names that list and says other heart conditions do not count on their own.

Re-run of just these two cases on Claude Opus (7 calls): all 10 criteria and both recommendations match the gold labels. The table above is the original 44-call run and was not re-run in full.
