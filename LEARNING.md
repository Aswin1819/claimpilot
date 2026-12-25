# Learning ClaimPilot

The goal: after a few sittings you can explain every box in the README diagram from memory, defend each design choice in an FDE interview, and rebuild a module without help.

## Reading order (about 3 hours)

1. **`CUSTOMER_BRIEF.md`** (10 min). Start with the user and the pain, not the code. Interviewers ask "who is this for and how do you know it works?" before anything else.
2. **One policy, raw.** Open `data/policies/cpap.json` and read `indications_limitations`. It is HTML, double-escaped by the API. Then run:
   ```
   cd backend
   .venv\Scripts\python -X utf8 -c "from claimpilot.policies import load_policies; [print(c.label, '|', c.text[:80]) for c in load_policies()['cpap']['clauses']]"
   ```
   Compare the two. This is what "structure-aware chunking" means.
3. **`backend/claimpilot/fhir.py`**. How a FHIR bundle becomes one-line "facts" that each keep their source reference. Open one file in `data/patients/` next to it.
4. **`criteria.py`**. The checklists. Note what is *not* here: the clause ids. Those are found by retrieval.
5. **`retrieval.py`**. BM25 written out in about 30 lines, two embedders, RRF, and reranking. Read `rrf()` until you can compute an example by hand.
6. **`redaction.py`**. The most important file for a healthcare buyer. Then read `tests/test_redaction.py`, especially the end-to-end test that scans every outgoing prompt.
7. **`llm.py`**. The `Judge` interface, the real Claude client (structured output into a Pydantic model), and the fake. Ask yourself why both get the same `guard`.
8. **`engine.py`**. The pipeline. Spend the most time on `check_criterion` and the citation validation block.
9. **`store.py` + `api.py`**. The audit hash chain (`audit`, `verify_audit_chain`) and the reviewer rules in `decide()`.
10. **`evals/LABELS.md` → `build_cases.py` → `run_evals.py` → `report.md`**. How the answer key is made, why it is not circular, and what each metric catches.
11. **`web/lib/api.ts`**, then `web/app/requests/[id]/page.tsx` and `components/CriterionCard.tsx`. The whole API contract is in one file.
12. **`DECISIONS.md`**. Re-read it last. Every decision should now make sense, or you should disagree with it, which is better.

## Key decisions and the one-line why

| Decision | Why (interview answer) |
|---|---|
| Checklist + retrieved clauses | Stable criterion ids make accuracy measurable. Retrieval still has to find and cite the clause, and that is measured (recall@3). |
| Hybrid BM25 + dense + RRF | Clinical text has exact tokens (AHI, PO2, E0601) that BM25 nails, and paraphrases that vectors catch. RRF fuses ranks without calibrating scores. |
| Reranker fused, not overriding | Measured: the off-the-shelf cross-encoder alone dropped recall@3 from 100% to 94.7%. Fusing kept the benefit without the loss. |
| One LLM call per criterion | Small context, independent failure, parallel calls, and one decision is easier to judge and to evaluate. |
| `insufficient` as a first-class answer | Missing paperwork should pend a request, not deny it. Abstention precision and recall are tracked. |
| Citations validated server-side | The model can only cite ids it was shown. A verdict without a valid citation is downgraded. That makes hallucinated evidence structurally hard. |
| Redact, alias, date-shift, then guard | Minimum necessary under HIPAA. Day offsets keep the timeline that coverage rules need. The guard fails closed. |
| Facts filtered to ≤ request date | Prevents "future leakage", the eval equivalent of training on the test set. |
| Hash-chained audit log | Cheap tamper evidence. Regulators ask "who saw what, who decided, and why". |
| Fake judge in CI | Pipeline regressions are caught for free. Model quality is a separate, keyed job. |

## How to talk about the numbers

- "Retrieval finds a correct clause in the top 3 for every one of 151 checks. Citation precision is 96%." This is judge-independent and real.
- "Criterion accuracy is 92% *with a heuristic stand-in judge*. The interesting part is the failure: it approves home oxygen on a years-old SpO2, because it ignores dates. I built the eval case for exactly that error, and it shows up as 3 unsafe approvals. With Claude I expect it to read 'day -1800'. That is the first thing I'd measure with a key."
- Small-n caveat: 39 cases, so ±3 points is noise.

## Exercises

### A. Rebuild one module without AI (pick one, about 1-2 hours each)

1. **`retrieval.py`**. Delete the `BM25`, `rrf` and `HybridIndex.search` bodies. Rewrite them from the docstrings. Pass `tests/test_policies_retrieval.py` and get clause recall@3 = 100% (`python evals/run_evals.py --judge fake --embedder hash --reranker none`).
2. **`redaction.py`**. Delete `scrub` and `assert_no_phi`. Rewrite them. Pass `tests/test_redaction.py`. Bonus: add street-address detection without the patient's own address list.
3. **`store.py` audit chain**. Delete `_event_hash`, `audit` and `verify_audit_chain`. Rewrite them. Pass `test_tampering_breaks_the_chain`. Then explain why hashing `ts.isoformat()` broke on SQLite and how the code handles it.

### B. Bugs to inject and debug

Inject one at a time, run the named check, then find the bug *from the symptom* before you look back at what you changed.

| # | Inject this | Symptom to look for | Where it shows |
|---|---|---|---|
| 1 | In `engine.patient_view`, drop the `f.when <= request_date` filter | Oxygen cases requested in 2021 suddenly see 2026 data | `test_no_facts_from_after_the_request_date` |
| 2 | In `redaction.RedactionContext.for_patient`, remove the `re.sub(r"\d+$", ...)` stripped-name branch | "Agustin reports snoring" leaks the name | `test_scrubs_names_with_and_without_synthea_digits` |
| 3 | In `engine.check_criterion`, skip the downgrade when citations are invalid | A hallucinated `E9999` passes as "met" | `test_hallucinated_citations_are_dropped_and_verdict_downgraded` |
| 4 | In `engine.condense_facts`, sort ascending instead of descending | Bariatric uses a 2008 BMI; accuracy drops | eval report: `bar.bmi` accuracy |
| 5 | In `retrieval.rrf`, use `rank` instead of `rank + 1` | Subtle: rankings barely move. Explain why RRF is robust to this | eval ablation table |
| 6 | In `engine.review`, remove the up-front alias assignment loop | Flaky alias ids between runs (thread race); prompt hashes change run to run | compare `prompt_sha256` in the audit log across two identical requests |
| 7 | In `policies._NCDParser`, don't reset `subheading` when a list closes | Oxygen §B.p6 (Group II) gets "Group I:" as its context | print clauses as in step 2 |
| 8 | In `store.verify_audit_chain`, drop `.astimezone(timezone.utc)` | Passes on SQLite; can fail on Postgres when the session time zone is not UTC | `python scripts/verify_postgres.py` |

### C. Extensions (good interview stories)

- Run the eval with Claude and write up the 5 most interesting disagreements with the gold labels. Which ones does the **label** get wrong?
- Add an LLM-graded faithfulness metric with a different model as the grader, and calibrate it against 20 hand labels.
- Add a fifth policy (an LCD after accepting the license). Count how much code changes. The answer should be: only `criteria.py` and the gold rules.
- Add role-based access: reviewers see PHI, auditors see only the audit log.
