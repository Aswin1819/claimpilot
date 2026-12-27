# Edge cases

Every case was tried on purpose, in a scenario run ([scenarios.md](scenarios.md)), in an automated
test, or both. "Fix" names the commit that changed the behaviour, and each fix has a regression
test. "Decision" points to DECISIONS.md where a person, not code, should make the call.

Before the scenario pass the backend had 82 tests; after it, 109. Closing the deferred cases
(real sign-in, identifiers in reasons, the patient-list audit, policy editions, stale chunks) took
it to 134. The newest ones are in `backend/tests/test_integrations.py`.

**Legend:** ✅ works as expected · 🔧 was wrong, now fixed · 📋 a decision, behaviour is deliberate · ⏳ deferred

## Patient data (FHIR)

| Case | Expected | Actual | Fix or decision |
|---|---|---|---|
| Required evidence missing (no sleep study) | Criterion "insufficient", recommendation "needs more info" | As expected (S3, real Claude) | ✅ |
| Two records contradict each other (two AHI values) | Both kept with their dates; the reviewer sees both | Both kept | ✅ test |
| Record marked entered-in-error, refuted or cancelled | Not used as evidence | No status filter before this pass | 🔧 49f97ea |
| Lab result with no value | Skipped | Not handled before this pass | 🔧 49f97ea |
| Resource with no id | Skipped, because it cannot be cited | Not handled before this pass | 🔧 49f97ea |
| Unknown code with no display text (e.g. ICD-10 Z99.89) | Shown as "unrecognized code ICD-10-CM Z99.89" | Silently dropped | 🔧 49f97ea |
| Status code with no display text ("active") | Shown as "active" | After the fix above, showed "unrecognized code condition-clinical active" (seen in S4) | 🔧 49f97ea |
| Malformed bundle (not a Bundle, broken entries) | 404 "patient not found", not a 500 | Not handled before this pass | 🔧 49f97ea |
| Unknown patient id | 404 | 404 (S2) | ✅ |
| Very long record (15,861 entries) | Each prompt stays small; the review still finishes | 752 entries kept, 64 s with real Claude, prompts under 12,000 characters (S3 + a 20,000-entry test) | ✅ test |

## Codes, services and policies

| Case | Expected | Actual | Fix or decision |
|---|---|---|---|
| Service with no policy (lumbar MRI) | Refused, with "route to the manual review queue" | Was a bare 422 "unknown service" | 🔧 49f97ea · 📋 D15 |
| Policy does not cover the case (BMI 32 for bariatric surgery) | "Likely deny" as advice; a physician decides | As expected (S5, S6) | ✅ |
| Request date in the future | 422 | Was accepted | 🔧 49f97ea |
| Payer changes a policy after a review | Open requests flagged, re-run on the new edition, versions audited | Nothing recorded which edition was used | 🔧 49f97ea · 📋 D18 |
| New edition published mid-month; one request's date of service is before it, one after | Each judged under the edition in force on its date of service | Only the newest edition existed | 🔧 66edf7b · 📋 D24 |
| A new edition applies to a request already reviewed | Still flagged; a re-run uses that edition | Flagged; re-run uses it | 🔧 66edf7b test |
| An edition that takes effect after the date of service | Shown as information, not applied | As expected | 🔧 66edf7b test |
| Date of service older than every edition on file | Earliest edition used, and the request says so | Silently used the only edition | 🔧 66edf7b · 📋 D25 |
| Date of service more than a year ahead | 422 | 422 | 🔧 66edf7b test |
| Two policy files claim one version with different text | Reload refused | 422 names the files' version | 🔧 66edf7b test |
| A new edition drops a clause (Postgres) | Its search row is deleted; reviews cannot cite it | Row stayed in `policy_chunks` | 🔧 66edf7b · 📋 D26 |
| Policy changes, checklist thresholds do not | Warned that the checklist is older than the policy | The re-run still asked "AHI at least 15" (S8) | 🔧 49f97ea · 📋 D19 |
| A policy file is edited without the version number changing | Still detected | Detected by the content hash | ✅ test |
| A decided request whose policy later changes | Left alone | Left alone (S8) | ✅ |

## Privacy (PHI)

| Case | Expected | Actual | Fix or decision |
|---|---|---|---|
| Name, phone, SSN, address, email, MRN and dates in the record | None of them reach the model | None in any captured prompt; dates become "day -1" | ✅ test |
| Free-text notes typed at intake | Stored, never sent to the model | Never sent | ✅ test |
| Patient names in the audit log or server logs | None | 0 of 39 audit events, 0 lines in 6 server logs (S7) | ✅ |
| A reviewer types a patient's name or phone into a decision reason | Removed before saving; the reviewer is told; clinical dates kept | Stored as typed | 🔧 66edf7b · 📋 D23 |
| A denial reason that was only identifiers | Refused: placeholders are not a reason | Would have been saved | 🔧 66edf7b test |
| Identifiers in intake notes or the expedite reason | Removed before saving | Stored as typed | 🔧 66edf7b test |
| A prompt that still contains PHI after redaction | The call is not made (fails closed) | Not made | ✅ test |

## Submissions

| Case | Expected | Actual | Fix or decision |
|---|---|---|---|
| Same patient and service submitted twice | 409 with a link to the open request | Second request created | 🔧 49f97ea |
| Two submits at the same instant | Exactly one request | One (the check runs under the write lock) | 🔧 49f97ea |
| Resubmission after a denial | Linked to the denied request; its reason shown | As expected (S5) | 🔧 49f97ea |
| "Resubmission" pointing at an approved or other request | 422 | 422 (S5) | 🔧 49f97ea |
| Expedited without a reason | Refused (10 characters or more) | Refused in the form and by the API (S4) | 🔧 49f97ea |
| Expedited request | Due in 72 h, top of the queue | As expected (S4) | 🔧 49f97ea · 📋 D17 |
| Deadline passes | "Overdue since …" badge | Shown | 🔧 49f97ea |

## The model

| Case | Expected | Actual | Fix or decision |
|---|---|---|---|
| Model times out or the CLI fails | 502, request saved as "review failed", error audited, "Run the review again" works | As expected | 🔧 49f97ea test |
| Model answers, then Windows still holds its temp folder | The answer is used | 500, good answer lost (S3, real Claude) | 🔧 49f97ea |
| Malformed JSON from the model | One retry, then "insufficient" | As expected | ✅ test |
| Model cites a fact it was not shown | Downgraded to "insufficient" | As expected | ✅ test |

## Roles and the final decision

| Case | Expected | Actual | Fix or decision |
|---|---|---|---|
| No sign-in | 401 | 401 | 🔧 49f97ea |
| Forged identity headers (`X-ClaimPilot-Role: physician`) | Ignored: 401 without a token, and no effect next to one | Anyone could be anyone (D16) | 🔧 66edf7b · 📋 D22 |
| Token signed with another key, expired, wrong issuer or audience, `alg: none`, garbage | 401 | 401 | 🔧 66edf7b test |
| Account with no ClaimPilot role, or two of them | 403 | 403 | 🔧 66edf7b · 📋 D22 |
| Administrator opens patients, requests or the audit log | 403 | 403 | 🔧 66edf7b test |
| Anyone but the administrator reloads policy files | 403 | 403 | 🔧 66edf7b test |
| Intake tries to decide | 403 | 403 (S3) | 🔧 49f97ea |
| Nurse tries to deny | 403 "send it to the medical director"; Deny greyed out | As expected (S3, S6) | 🔧 49f97ea · 📋 D17 |
| Reviewer decides their own submission | 403 | 403 | 🔧 49f97ea |
| Decision recorded under someone else's name | 403 (the name must be the signed-in user) | 403 | 🔧 49f97ea |
| Non-compliance user opens the full audit log or verify | 403 | 403 (S7) | 🔧 49f97ea |
| The AI's "likely approve" | Still waits for a person | Waited until the nurse approved (S4) | ✅ test |
| Opening the patient list | Audited (person, role, how many shown) | Not audited | 🔧 66edf7b · 📋 D20 |

## Audit log

| Case | Expected | Actual | Fix or decision |
|---|---|---|---|
| A row edited in the database | Verify fails at that row | "broken at event 21" (S7) | ✅ |
| Newest rows deleted | Detected | Plain verify cannot see it; the pinned head hash does (S7) | 🔧 49f97ea · 📋 D21 |
| Who saw what | Every view with person and role | As expected (S7) | 🔧 49f97ea |

## Deferred

Nothing from the scenario pass is open. Known limits, recorded in DECISIONS.md:

- A name the patient record does not hold (a relative, another clinician) is not removed from a
  reason (D23). That would need a name-recognition model.
- Tokens live in the browser's sessionStorage; production would add a backend-for-frontend (D22).
