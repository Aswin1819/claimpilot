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
