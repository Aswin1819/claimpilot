# ClaimPilot: prior-authorization review copilot

> **DEMO ONLY. NOT FOR CLINICAL OR COVERAGE USE.** All patients are synthetic ([Synthea](https://synthetichealth.github.io/synthea/)); there is no real PHI anywhere in this repository. Recommendations are decision support for a human reviewer, who makes every final decision. Not validated, not HIPAA-certified.

![Review screen: each criterion with the cited patient record and the cited policy clause side by side, and the reviewer's decision panel](docs/images/review.jpg)

## The business problem

A utilization-management (UM) nurse at a health plan reviews 30-60 prior-authorization requests a day. Most of that time goes to reading, not judging: finding the BMI, the sleep-study result or the qualifying oxygen saturation in an exported record, then finding the matching paragraph in a coverage policy PDF. CMS rule CMS-0057-F (effective 2026) sets decision deadlines of 7 days (72 hours if expedited) for Medicare Advantage plans. Every denial needs a specific reason grounded in policy. "The AI denied it" is not a defensible reason, and plans have been sued over exactly that.

ClaimPilot does the reading and leaves the judgement to the nurse. For a request like *patient X needs home oxygen*, it:

- pulls the patient's FHIR record and finds the governing CMS coverage policy,
- checks each criterion on its own,
- shows **the exact patient record and the exact policy clause side by side** for every check.

When the record cannot settle a criterion, it says *insufficient evidence* instead of guessing. The output is *likely approve / needs more info / likely deny*. A nurse approves or pends; only a physician can deny, and nobody decides their own submission. Overrides and denials need a written reason, and everything lands in a tamper-evident audit log. Expedited requests are due in 72 hours and standard ones in 7 days (CMS-0057-F), duplicates are refused, resubmissions link to the denial, and a payer policy change is flagged on every open request. See [CUSTOMER_BRIEF.md](CUSTOMER_BRIEF.md) for the user, the buyer and the success metric (median handling time -40%, with the appeal-overturn rate flat or lower).

## Architecture

```
request ──► FHIR facts (dated ≤ request) ──► per criterion:
                                               ├─ policy clauses: BM25 + dense (RRF) + cross-encoder rerank
                                               ├─ patient facts:  hybrid search + keyword safety net
                                               ├─ PHI redaction: aliases, date offsets, scrub, fail-closed guard
                                               ├─ judge (Claude, structured output) → met / not_met / insufficient + citations
                                               └─ citation check: ids the model was not shown are dropped; uncited verdicts → insufficient
                                             ──► recommendation ──► human reviewer ──► hash-chained audit log
```

| Layer | Stack |
|---|---|
| API | FastAPI, SQLAlchemy 2, SQLite by default or Postgres + pgvector (docker-compose) |
| Retrieval | BM25 + fastembed `bge-small-en-v1.5` dense vectors, reciprocal-rank fusion, `ms-marco` cross-encoder rerank |
| Judge | Claude: the local Claude Code CLI (`claude_code`) or the Claude API (`anthropic`); an offline `fake` judge for tests and CI |
| Safety | PHI redaction with a fail-closed guard on every outgoing prompt; citations checked against what the model was shown; audit log hash-chained under a lock |
| UI | Next.js 16, React 19, Tailwind v4 design tokens (teal accent, light and dark), Radix primitives, lucide icons |
| Quality | pytest (109 tests), ruff, ESLint, Prettier, an eval gate in CI; 8 real-world scenarios run end to end ([docs/scenarios.md](docs/scenarios.md)) |

**Real data:** 4 CMS National Coverage Determinations fetched from the public Medicare Coverage Database API (CPAP 240.4, Home Oxygen 240.2, Bariatric Surgery 100.1, LDCT Lung Screening 210.14), and 32 patients from the published Synthea FHIR R4 sample.

## Results

39 labelled cases (32 patients × 4 policies), 151 criterion checks. Labels come from documented rules over the full structured record ([evals/LABELS.md](evals/LABELS.md)).

**Real Claude, 12-case subset** ([evals/report_real_claude.md](evals/report_real_claude.md)): Claude Opus through the `claude_code` judge, 44 calls, 2026-12-25. The fake column is the offline judge on the **same** 12 cases.

| | Real Claude (opus) | Offline fake, same cases |
|---|---|---|
| Criterion accuracy | **95.5%** (42/44) | 86.4% |
| Recommendation accuracy | **100%** (12/12) | 75.0% |
| Unsafe approvals (gold deny → said approve) | **0** | 2 |
| Clause / evidence citation precision | 100% / 100% | 95.7% / 85.7% |
| Faithfulness (cited ids real, numbers grounded) | 97.7% (43/44) | 100% |
| Abstention precision / recall | 95.2% / 95.2% | 90.5% / 90.5% |

Claude caught both stale-oxygen traps that the fake judge approves: it read the `day -2177` age of the test and said *not met* for time of need. Its two criterion misses are disputes with the label rules, not careless errors:

- **case-001:** the record says "sleep apnea", not *obstructive* sleep apnea, and Claude said *insufficient*.
- **case-019:** it counted active ischemic heart disease, because the prompt's guidance says "respiratory or cardiac condition", while the label rule lists only heart failure.

Both misses traced back to the prompt guidance, which said something different from the frozen label rules. The guidance now matches the rules, and a re-run of those two cases (7 calls) matches gold on all 10 criteria; the full 44-call table above was not re-run. Its one unfaithful rationale quotes a venous PO2 value from a fact it did not cite. Twelve cases is a small sample: one flipped answer moves criterion accuracy by about 2 points.

**Full set, offline fake judge** ([evals/report.md](evals/report.md)): 39 cases, 151 checks.

| | Offline fake judge |
|---|---|
| Clause recall@3 (retrieval, judge-independent) | **100%** |
| Clause citation precision | 95.7% |
| Criterion accuracy | 92.1% |
| Recommendation accuracy | 89.7% |
| Unsafe approvals | 3 (all stale oxygen tests) |
| Faithfulness | 100% |
| Abstention precision / recall | 92.6% / 96.2% |

These numbers measure the pipeline (retrieval, redaction, citations, aggregation), not Claude. The stand-in ignores dates, so it approves home oxygen on a years-old low SpO2 reading. That is exactly the error the eval is built to catch (`unsafe_approvals`).

## Screens

| Work queue | New request |
|---|---|
| ![Work queue with filters and AI recommendation badges](docs/images/queue.jpg) | ![Intake form with the criteria checklist and patient summary](docs/images/intake.jpg) |
| **Audit log** | **Review, dark mode** |
| ![Audit log with the verified hash chain](docs/images/audit.jpg) | ![Review screen in dark mode](docs/images/review-dark.jpg) |

## Quickstart

### Option A: no Docker (SQLite), verified on Windows

```
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt     # (macOS/Linux: .venv/bin/pip)
.venv\Scripts\python -m uvicorn claimpilot.api:app --port 8103

cd ..\web
npm install
npm run build
npm start                                             # http://localhost:3103
```

On first start the API downloads the local embedding and reranker models (~150 MB, once). To skip them, set `CLAIMPILOT_EMBEDDER=hash CLAIMPILOT_RERANKER=none`. The models are cached where `FASTEMBED_CACHE_PATH` points (default: the system temp folder). `/api/health` says which judge is active. All settings are listed in [.env.example](.env.example).

### Option B: Docker (Postgres + pgvector, API, web)

```
cp .env.example .env            # optional: add ANTHROPIC_API_KEY
docker compose up --build       # web http://localhost:3103 · API http://localhost:8103/docs · Postgres :5503
```

This path is **written but not yet run** (see "Not verified"). The Postgres + pgvector code path was verified separately without Docker (`scripts/verify_postgres.py`).

### Which model judges the criteria (`CLAIMPILOT_LLM_PROVIDER`)

| Value | What it uses | When |
|---|---|---|
| `claude_code` | The installed Claude Code CLI, headless (`claude -p --output-format json --max-turns 1`, no tools), on **your own Claude login**. Model `CLAIMPILOT_CLAUDE_CODE_MODEL`, default `opus`. | Local runs (the default when the CLI is installed) |
| `anthropic` | The Claude API through the `anthropic` SDK. Needs `ANTHROPIC_API_KEY`. Model `CLAIMPILOT_LLM_MODEL`. | Deployments and the CI `eval-claude` job |
| `fake` | Offline heuristic. No network. | Tests and CI |
| `auto` (default) | `anthropic` if `ANTHROPIC_API_KEY` is set, else `claude_code` if `claude` is on PATH, else `fake`. | |

The `claude_code` judge:

- runs the same PHI guard first,
- removes `ANTHROPIC_API_KEY` and `CLAUDECODE` from the CLI's environment, so it can only use the subscription login,
- asks for JSON, validates it, and retries once.

If the CLI reports an error (for example an expired login or a usage limit), the request fails with HTTP 502, a generic message and an `llm.error` audit event. The details go to the server log, not to the browser. If your login has expired, run `claude` and sign in again.

### Tests, lint, evals, data

```
cd backend && .venv\Scripts\python -m pytest -q          # 109 tests, offline
ruff check . && ruff format --check .                    # Python lint + format (config: ruff.toml)
cd web && npm run lint && npm run typecheck && npm run format:check
python evals/run_evals.py --judge fake --gate            # what CI runs
python evals/run_evals.py --judge fake --ablation        # + retrieval ablation table
python evals/run_evals.py --judge claude_code --subset   # real Claude, 12 cases, 44 calls (cap 50)
python evals/run_evals.py --rescore evals/results/claude_code_opus-subset.json   # re-score a saved run, no calls
python scripts/verify_postgres.py                        # Postgres+pgvector path, no Docker (uses pgserver)
python scripts/fetch_data.py                             # re-download raw Synthea + NCDs (not in git)
```

## Security notes

- **PHI never leaves in a prompt.** Patient and resource ids become aliases (`E1`, `E2`…), dates become day offsets, ages follow Safe Harbor, and names, addresses, phone numbers and identifiers are scrubbed. A fail-closed guard scans the patient-facts section of every outgoing prompt (identifiers plus SSN, phone, email, ZIP+4 and date patterns). It blocks the call, with a `llm.blocked_phi` audit event, if anything slips through.
- **Citations are checked.** A verdict may only cite facts and clauses the model was actually shown. Anything else is dropped, and an uncited verdict becomes *insufficient*.
- **The audit log is tamper-evident.** Every event stores the hash of the one before it. Writes are serialized (a process lock, plus a Postgres advisory lock), so concurrent requests cannot fork the chain. `/api/audit/verify` re-checks the whole chain and returns the head hash; keep that hash elsewhere and pass it back as `pinned_head` to detect deleted newest rows. Only the compliance role can read the full log.
- **Input validation.** Patient ids are restricted to a safe pattern (no path traversal), reasons are trimmed, request dates cannot be in the future, and a decided request cannot be decided again (409).
- **Roles are enforced on the server; sign-in is a demo.** Four roles (intake, nurse, physician, compliance) decide who may submit, approve, deny and read the audit log, and the recorded reviewer is always the signed-in user. But the identity comes from two headers set by the user picker, so anyone who can reach the API can claim any role. A real deployment needs SSO, TLS and a BAA-covered model endpoint (DECISIONS.md D16).

## Verified on the build machine

- `pytest`: 109 passed. Coverage includes:
  - the `claude_code` judge with a stand-in CLI;
  - redaction, including an end-to-end "no identifier in any outgoing prompt" check for 12 patients × 4 services;
  - short-name scrubbing, and the guard on phone and date patterns;
  - citations limited to shown aliases;
  - path-traversal ids and API rules;
  - audit tamper detection, truncation against a pinned head, and concurrent audit writers;
  - role boundaries, duplicate and concurrent submissions, resubmissions, policy changes, malformed FHIR, LLM timeouts (`tests/test_real_world.py`);
  - frozen labels.
- `ruff check` and `ruff format --check` clean. ESLint, `tsc --noEmit`, Prettier and `npm run build` clean.
- Eval gate passed (fake judge). Ablation: hash / bge-small / bge-small + reranker all reach 100% clause recall@3.
- Postgres + pgvector (via `pgserver`, no Docker): the API flow ran on Postgres, the audit chain was valid, and pgvector and numpy dense rankings agree 4/4.
- End to end in the browser with real Claude (2026-12-25), light and dark, desktop and mobile:
  - intake, then the criterion checklist with cited evidence;
  - approval without a reason is blocked;
  - an override with a reason is recorded;
  - the audit page shows the chain verified.
  - Three live requests (bariatric → needs more info, oxygen → likely deny, oxygen → likely approve) all matched their gold labels.
- Real-world scenario pass (2026-12-26): 8 scenarios through the API and the web app as four users, 3 with real Claude (11 of 11 criteria matched the gold labels). It found 3 bugs, all fixed with tests: a Windows temp-folder error that discarded good answers, status codes shown as "unrecognized code", and criterion checklists that went stale when a policy changed. See [docs/scenarios.md](docs/scenarios.md) and [docs/edge-cases.md](docs/edge-cases.md).
- Real Claude eval (2026-12-25): 44 calls on Claude Opus, all valid JSON, 0 errors. Numbers above.

**Not verified:** `docker compose up` (Docker engine not available during this run), the full 151-check set on real Claude (capped at 50 calls per run on purpose), the `anthropic` API judge (no API key).

## Repository map

| Path | What |
|---|---|
| `backend/claimpilot/` | `fhir.py` facts · `policies.py` chunking · `retrieval.py` BM25/dense/RRF/rerank · `redaction.py` PHI · `llm.py` judges · `criteria.py` checklists · `engine.py` pipeline · `store.py` DB + audit · `api.py` FastAPI |
| `backend/tests/` | pytest suite |
| `web/` | Next.js UI (queue, intake, review, audit); `components/ui/` holds the design-system primitives |
| `evals/` | `cases.jsonl` labels, `build_cases.py`, `run_evals.py`, reports, `thresholds.json`, `promptfoo/` |
| `data/policies/`, `data/patients/` | processed NCDs and slimmed Synthea bundles (committed) |
| `scripts/` | data fetch/prepare, Postgres verification |
| `docs/guide/claimpilot-guide.pdf` | the whole project as one learning guide, with diagrams. Rebuild: `cd docs/guide; npm install; python build.py` |
| `docs/scenarios.md` · `docs/edge-cases.md` | the real-world scenarios and every edge case tried |
| `docs/images/` | screenshots |
| `DECISIONS.md` · `LEARNING.md` · `CUSTOMER_BRIEF.md` | why, how to learn it, who it's for |

## License

[MIT](LICENSE). Data sources: CMS Medicare Coverage Database (public domain US government work); Synthea sample data (Apache-2.0, synthetic).
