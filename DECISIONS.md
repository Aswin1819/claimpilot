# Decisions

Decisions that would normally go to the product owner. For each one I scored the options, picked one, and wrote down why, so you can disagree with the reasoning rather than guess at it. Scores are 1 (poor) to 5 (good).

## D1. Which coverage policies: NCDs, not LCDs or commercial payer policies

| Option | Real & public | Clear criteria | Access friction | Score |
|---|---|---|---|---|
| **CMS NCDs via the Medicare Coverage Database API** | 5 | 4 | 5 (no key, no license) | **14** |
| CMS LCDs (e.g. MRI lumbar spine) | 5 | 4 | 2 (the API needs you to accept the AMA CPT license) | 11 |
| Commercial payer PDFs (Aetna, UHC) | 4 | 4 | 2 (PDF scraping, terms of use) | 10 |

**Picked:** NCD 240.4 CPAP, 240.2 Home Oxygen, 100.1 Bariatric Surgery, 210.14 LDCT Lung Screening. Getting LCDs would mean accepting a license agreement, which I may not do on your behalf. The task's example services (lumbar MRI, knee arthroplasty) live in LCDs or have no NCD, so I swapped in services with NCD-level, numeric criteria. *Needs the user:* if you want LCDs, accept the license through the MCD API's license endpoint yourself.

## D2. Patient data: the published Synthea sample, not a fresh Synthea run

Running Synthea needs Java, which this machine does not have. The published FHIR R4 sample (117 bundles, downloaded 2026-12-24) is real Synthea output. **Consequence:** only a few patients have the conditions we need (3 sleep apnea, 1 BMI ≥ 35), and Synthea never records AHI, pack-years or CPAP education. The eval set is honest about that: many labels are `insufficient`, which is what real prior-auth packets look like too. A follow-up could run Synthea with a seeded module to raise the approve rate.

## D3. Criteria: a curated checklist per service; clauses are still retrieved

| Option | Measurable | Robust | Realistic | Score |
|---|---|---|---|---|
| **Curated checklist + retrieved clauses** | 5 | 4 | 5 (payers use criteria checklists, e.g. InterQual, MCG) | **14** |
| LLM extracts the criteria from the policy at request time | 2 (criterion ids shift between runs) | 2 | 3 | 7 |
| Hard-coded clause per criterion (no retrieval) | 4 | 3 | 3 | 10 |

Retrieval still has to find the backing clause, and recall@3 is measured. The checklist does not name the clause, so the RAG is genuinely tested.

## D4. One LLM call per criterion, not one per request

Smaller prompts, one decision per call, independent failures (one refusal or schema failure only downgrades that one criterion), and the calls run in parallel. Cost: 3-5 calls per request. At about 2k input tokens each on Sonnet 5.6 that is roughly $0.03 per request.

## D5. Model: `claude-sonnet-5-6` with structured output, effort `low`

The brief names Sonnet 5.6 as the shared default. Structured output (`messages.parse` + a Pydantic `Verdict`) removes JSON parsing failures. Each call is one bounded judgement, so effort `low` keeps latency and cost down. Raising it is a one-line change to measure with the eval. A refusal or schema failure maps to `insufficient` (abstain). **Not verified against the live API:** no key was available (see Needs the user). The server-side refusal-fallback beta is not wired in, because I could not test it.

## D6. Embeddings: local `bge-small-en-v1.5` via fastembed, hash fallback

| Option | Quality | Runs offline / in CI | PHI stays local | Score |
|---|---|---|---|---|
| **fastembed bge-small (ONNX, CPU)** | 4 | 4 (needs a one-time 67 MB download) | 5 | **13** |
| Voyage / OpenAI embedding API | 5 | 2 | 2 (patient facts would leave the system) | 9 |
| Hash n-gram vectors only | 2 | 5 | 5 | 12 |

Patient facts are embedded too, so a hosted embedding API would be a second PHI egress path. Local wins. The hash embedder is the CI/test fallback.

## D7. Reranker: cross-encoder *fused* with the hybrid order, not replacing it

Measured on the eval: with the MS MARCO MiniLM cross-encoder **overriding** the order, clause recall@3 fell from 100% to 94.7%. The model was trained on web search, not policy text. **Fusing** its ranking with the hybrid ranking (RRF) restored 100%. I kept the reranker (requirement) in fused form, and the numbers are in `evals/report.md`. The corpus is small (17-36 clauses per policy), so recall saturates; the reranker earns more on larger policy sets.

## D8. Database: SQLite by default, Postgres + pgvector in Docker; both verified

Docker is not installed on this machine. SQLite gives a zero-setup path. On Postgres, policy embeddings live in a `vector(384)` column and the dense half of policy search runs in SQL (`<=>`). I verified this without Docker using `pgserver` (a pip package that bundles Postgres + pgvector): `scripts/verify_postgres.py` runs the API flow on Postgres and checks that pgvector and numpy rankings agree (4/4). **Not verified:** `docker compose up` itself.

## D9. PHI: minimise, alias, shift dates, scrub, then guard (fail closed)

Safe Harbor-style de-identification before every LLM call: no Patient resource fields, ages over 89 collapsed to "90 or older", resource ids replaced with aliases, dates turned into day offsets, free text scrubbed, then a final guard that raises if any known identifier is still in the outgoing text. Date offsets keep clinical timing, which coverage depends on ("test within 2 days of discharge"). Day offsets plus age are still quasi-identifiers. That is acceptable under a BAA with the model vendor, not as a claim of full de-identification. See CUSTOMER_BRIEF risks.

## D10. Audit log: hash chain in the same database

Every request, recommendation (with prompt hashes, not prompts), view, decision and override is an append-only row carrying the previous row's SHA-256. `GET /api/audit/verify` detects edits and deletions, and a test tampers with a row to prove it. A real deployment would also ship events to WORM storage, because a DB admin could rewrite the whole chain.

## D11. Reviewer rules

Every final decision is human. Overriding the AI recommendation needs a reason of at least 10 characters. Any denial needs a written reason (CMS requires specific denial reasons in notices). Opening a request is itself audited, since PHI access must be logged. Who may approve, pend or deny is in D17.

## D12. Eval tooling: own runner + promptfoo, CI gate on the fake judge

The metrics we need (clause/evidence citation correctness, abstention precision, unsafe approvals) are case-structure-aware, so `evals/run_evals.py` computes them and writes `report.md`. promptfoo wraps the same cases (`evals/promptfoo/`) for its viewer and per-case pass/fail. The CI gate runs offline with the fake judge, so it catches *pipeline* regressions for free. Real-model evals run only where a key exists.

## D13. Frontend: Next.js 16, not 15

The UI agent found a high-severity PostCSS advisory pulled in by `next@15` and moved to `next@16.5.3` (`npm audit`: 0 vulnerabilities).

## D14. Local runs use the Claude Code CLI on the user's own login

**Context.** The user asked to test locally on their Claude subscription, through their Claude Code login, and to add the API-key path later.

| Option | For | Against | Score |
|---|---|---|---|
| CLI subprocess: `claude -p --output-format json --max-turns 1 --tools ""` | Already installed; uses the existing login; no new dependency; easy to fake in tests | One process per call (slower); output format tied to the CLI version | **4/5** |
| `claude-agent-sdk` package | Typed Python API | New dependency; it also runs the CLI underneath | 3/5 |
| Only the Anthropic API | One code path | Needs an API key the user does not want to use yet | 2/5 |

**Choice:** a `claude_code` provider next to `anthropic` and `fake`, picked by `CLAIMPILOT_LLM_PROVIDER`; `auto` picks it when there is no API key and the CLI is on PATH. The system prompt goes in a file (`--system-prompt-file`) and the user prompt on stdin, so no prompt text passes through Windows command-line quoting. The child runs in an empty temp folder (no project `CLAUDE.md`), with no tools, no MCP servers and no saved session. `--bare` is not used: it ignores the OAuth login. `ANTHROPIC_API_KEY` is removed from the child's environment so a stray key is never billed; `CLAUDECODE` is removed so the CLI does not refuse to start inside another Claude Code session. The PHI guard runs before the call, exactly as for the API. Real-model eval runs on the subscription are capped at 50 calls (`evals/subset_real.json`, 44 calls), and their numbers are reported separately from the offline judge's.

---

The decisions below came out of the real-world scenario pass (see `docs/scenarios.md` and `docs/edge-cases.md`).

## D15. A service with no policy (lumbar MRI): refuse and route, do not improvise

| Option | Safe | Useful to intake | Effort | Score |
|---|---|---|---|---|
| **Refuse with 422 that names the supported services and says "route to the manual review queue"** | 5 | 4 | 5 | **14** |
| Let the model review against general medical knowledge | 1 | 4 | 4 | 9 |
| Write an MRI policy ourselves | 2 | 4 | 2 | 8 |

**Picked:** refuse and route. The MRI rules live in LCDs behind the AMA CPT licence (D1), and an invented policy would look authoritative while being wrong. *Needs the user:* a real deployment needs a manual-review queue to route to; that is a workflow outside ClaimPilot.

## D16. Who is signed in: demo headers, not real sign-in

| Option | Realistic | Works offline in a demo | Effort | Score |
|---|---|---|---|---|
| **Two headers (`X-ClaimPilot-User`, `X-ClaimPilot-Role`) set by a user picker** | 2 | 5 | 5 | **12** |
| OIDC sign-in (e.g. Entra ID, Okta) | 5 | 1 | 2 | 8 |
| Local username and password table | 3 | 4 | 3 | 10 |

**Picked:** headers. Every role rule is enforced on the server, so swapping in real sign-in changes one function (`current_user`). The headers can be forged by anyone who can call the API, which is why the README and the app say "demo only". A password table would be the worst of both: real secrets to look after, still not how a clinic signs in.

## D17. Who may deny, and how fast

| Option | Matches payer practice | Safe | Score |
|---|---|---|---|
| **Nurse approves or pends; only a physician denies; nobody decides their own submission** | 5 | 5 | **10** |
| Any reviewer can do anything | 2 | 2 | 4 |

**Picked:** physician-only denials. In utilization management an adverse decision must be made by a clinician of the right kind, usually a physician; nurses approve or send the case up. Turnaround follows CMS-0057-F: 72 hours for expedited, 7 calendar days for standard, stored as `due_at`. An expedited request needs a written reason (10+ characters) so the label is not used to jump the queue.

## D18. When the policy changes: flag, do not block

| Option | Safe | Keeps work moving | Score |
|---|---|---|---|
| **Flag open requests reviewed on an older edition; offer a re-run; the reviewer decides which edition applies** | 4 | 5 | **9** |
| Block decisions until a re-run | 4 | 2 | 6 |
| Re-run everything automatically on deploy | 3 | 4 | 7 |

**Picked:** flag. A request dated before the change may legally fall under the old edition, so blocking or silently re-running could be wrong. The audit keeps the edition used (version, effective date, content hash) for every review and re-run. New policy files take effect on restart or deploy (the policies are cached). *Deferred:* keep every edition and choose by the request's date.

## D19. Pin each criterion checklist to the policy edition it was written from

| Option | Catches stale thresholds | Effort | Score |
|---|---|---|---|
| **Pin version + content hash per service; warn on every request when the policy in force differs; a test fails on mismatch** | 5 | 5 | **10** |
| Generate the checklist from the policy text with the model | 3 | 2 | 5 |
| Rely on people remembering | 1 | 5 | 6 |

**Picked:** the pin. Found in scenario S8: version 4 lowered the AHI threshold to 10, retrieval cited the new clause, but the question still said 15. The checklist is written by people on purpose (see `criteria.py`); the pin just makes forgetting to update it visible.

## D20. Audit what a person looked at, not every list

**Picked:** opening a request and opening a patient summary are audited with the person and role; the queue and the patient picker are not. Score 4/5. Auditing every list view would bury the events that matter ("who opened this patient's record") under noise. HIPAA access reviews ask about record access, and a list shows names only.

## D21. Detecting deleted rows: a pinned head hash, not an outside anchor

| Option | Catches a cut-off tail | Effort | Score |
|---|---|---|---|
| **Show the head hash; let compliance keep it outside the database and check it later** | 4 | 5 | **9** |
| Write the head hash to an append-only store (WORM bucket, transparency log) on a schedule | 5 | 2 | 7 |
| Nothing (plain chain only) | 1 | 5 | 6 |

**Picked:** the pin. A hash chain alone cannot see the newest rows being deleted: what is left still verifies. Scenario S7 showed that, and showed the pin catching it. In production the scheduled anchor is the right next step; the check code is the same.
