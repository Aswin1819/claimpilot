# Real-world scenarios

Eight situations a clinic's prior-authorization team meets every week. Each was run end to end on a
Windows laptop: through the API and the web app in Chrome, as the four demo users. Three of them
used real Claude (Opus, through the Claude Code CLI on a subscription). The other five used the
offline judge, because their point is the workflow and not the model.

All patients are synthetic (Synthea). The names below are generated names, not real people.

## The team

| Demo user | Role | Can do | Cannot do |
|---|---|---|---|
| Maya Chen | Intake coordinator | Submit requests and resubmissions; read the queue | Decide anything; read the audit log |
| J. Rivera, RN | Nurse reviewer | Approve, pend; re-run a review; read one request's audit trail | Deny; decide a request they submitted |
| Dr. A. Okafor | Physician (medical director) | Everything a nurse can, plus deny | Decide a request they submitted |
| S. Patel | Compliance officer | Read everything, the full audit log and chain verification | Submit or decide |

The identity comes from the user picker in the header (two HTTP headers). It is a demo stand-in
for single sign-on. See DECISIONS.md D16.

## Summary

| # | Scenario | Who | Judge | Result |
|---|---|---|---|---|
| S1 | Routine CPAP request | Intake | offline | Needs more info; 5 of 5 criteria match the gold labels |
| S2 | Lumbar MRI request (no policy) | Intake | none | Refused with 422 and "route to manual review" |
| S3 | Long record, missing sleep test | Nurse | real Claude | Needs more info, 5 of 5 match; nurse pends, cannot deny. **Found bug 1** |
| S4 | Expedited oxygen after discharge | Intake, nurse | real Claude | Likely approve, 3 of 3 match; due in 72 h, top of queue; duplicate blocked |
| S5 | Resubmission after a denial | Physician, intake | offline | New request linked to the denial; bad links refused |
| S6 | "Why was this flagged?" | Nurse, physician | real Claude | Likely deny, 3 of 3 match; nurse escalates, physician denies |
| S7 | Compliance audit | Compliance | none | Who saw what; an edited row and a deleted row are both caught |
| S8 | Payer policy changed mid-month | Nurse | offline | Change flagged, re-run on the new version. **Found bug 3** |

Bug 2 (status text) was found in the web app during S4. All three are fixed, each with a
regression test. See [edge-cases.md](edge-cases.md).

---

## S1. Routine CPAP request

- **Who:** Maya, intake coordinator.
- **Goal:** submit a CPAP request for Agustin437 Bauch723 and get it into the nurse's queue.
- **What good looks like:** the request is accepted, the AI checks all five CPAP criteria, and the
  missing parts are named so the nurse knows what to ask the provider for.

**What happened.** Request #4 was accepted. The review took 3.4 s. Adult, OSA diagnosis and sleep
test were met. The AHI value and the CPAP education note were "insufficient". The recommendation
was *needs more info*. All five criteria match the hand-made gold labels for this case.

## S2. Lumbar MRI request: a service with no policy

- **Who:** Maya.
- **Goal:** submit an MRI of the lumbar spine, a very common prior-auth request.
- **What good looks like:** the system does not guess. ClaimPilot has no MRI policy (the MRI rules
  are in LCDs, which need an AMA licence; see D1), so it must say so and send the request to people.

**What happened.** The API answered 422: *"ClaimPilot has no coverage policy for
'mri_lumbar_spine'. Supported: cpap, home_oxygen, bariatric_surgery, ldct_lung_screening. Route
this request to the manual review queue."* The web form offers only the four supported services.
A request date in the future also gets a 422, and an unknown patient id gets a 404.

## S3. Nurse reviewer, long record, missing documentation (real Claude)

- **Who:** J. Rivera, RN.
- **Goal:** decide a CPAP request for Adelaide981 Blick895, whose record has 15,861 entries and no
  sleep-study result.
- **What good looks like:** the AI finds the diagnosis in the long record and says plainly that the
  sleep test, AHI and education note are missing. The nurse pends the request and asks for them.
  The nurse cannot deny.

**What happened.**

1. The first review failed with a 500 after 53 s. Claude had answered, but on Windows the CLI's
   child process still held its temporary folder, and deleting the folder raised WinError 32.
   **Bug 1, fixed:** cleanup errors no longer fail the review. The request stayed in the queue as
   *review failed*, and the nurse used "Run the review again".
2. The re-run took 64 s. The 15,861 entries were cut down to the 752 that matter. Adult and OSA
   were met; sleep test, AHI and education were *insufficient*. That is *needs more info*, and 5 of
   5 criteria match the gold labels.
3. The nurse tried to deny: 403, *"only a physician reviewer can deny a request. Pend it and send
   it to the medical director."* The nurse pended it with the reason "Asked the sleep clinic to fax
   the polysomnography report with AHI, and the CPAP education note."
4. Maya (intake) tried to approve it: 403.

```mermaid
sequenceDiagram
  actor M as Maya (intake)
  participant API
  participant AI as Claude (judge)
  actor N as J. Rivera, RN
  M->>API: submit CPAP request
  API->>AI: 5 criteria, redacted facts only
  AI-->>API: answer, then temp-folder error (bug 1)
  API-->>M: 500, request saved as "review failed"
  N->>API: Run the review again
  API->>AI: 5 criteria
  AI-->>API: 2 met, 3 insufficient
  N->>API: deny
  API-->>N: 403: only a physician can deny
  N->>API: pend + "send the sleep study"
```

## S4. Expedited oxygen request after discharge (real Claude, in the web app)

- **Who:** Maya submits; J. Rivera decides.
- **Goal:** Grant908 Sporer811 was discharged after COVID-19 pneumonia with a resting SpO2 of 83%.
  Waiting a week could harm him.
- **What good looks like:** the expedited choice needs a written reason, the decision deadline is
  72 hours (CMS-0057-F) instead of 7 days, the request goes to the top of the queue, and a second
  click on Submit does not create a second request.

**What happened.**

1. In the form, choosing *Expedited* showed a "Why it cannot wait" field that needs at least 10
   characters. Maya typed the reason and submitted.
2. Real Claude took 9.7 s: hypoxemia, test at time of need and qualifying condition all met. That
   is *likely approve*, and 3 of 3 criteria match the gold labels. The page shows the red
   "Expedited" badge and "Decide by" 72 hours later.
3. Maya submitted the same patient and service again. The form showed "This request is already
   open" with a link to request #3. No second request was made.
4. In the nurse's queue, #3 was first, then the standard requests by deadline.
5. The nurse approved. That matches the AI, so no reason was needed. The AI did not approve
   anything itself: the request waited in the queue until a person decided.
6. In this run the patient summary showed "status: unrecognized code condition-clinical active" on
   every condition. **Bug 2, fixed:** a status is a short code without display text, so the code
   itself ("active") is now shown.

## S5. Resubmission after a denial

- **Who:** Dr. Okafor denies; Maya resubmits.
- **Goal:** Alejandrina481 Johnson679's bariatric request was denied (BMI under 35). The provider
  then sends records of a supervised diet program.
- **What good looks like:** the new request points at the denied one, so the next reviewer sees the
  earlier reason. A "resubmission" that points at the wrong request is refused.

**What happened.** The AI said *likely deny* (3 of 3 match the gold labels). Dr. Okafor denied #5
with a reason that cites NCD 100.1. On the request page, a "Resubmit with new documentation" button
opened the intake form with the patient and service filled in. Request #6 was created with
`resubmission_of: 5`, and its page shows "Resubmission of request #5" with the denial reason and
the reviewer's name. A resubmission that points at an approved request got a 422.

## S6. A physician asks "why was this flagged?" (real Claude)

- **Who:** J. Rivera, RN, then Dr. Okafor.
- **Goal:** the ordering physician of Garland107 Runolfsdottir785 calls to ask why home oxygen was
  flagged.
- **What good looks like:** the nurse can answer from the screen in under a minute: which
  criterion failed, on which result, under which clause. The nurse cannot deny, so the case goes to
  the medical director, who decides.

**What happened.** Real Claude took 14.6 s: hypoxemia *not met*, time of need met, condition
*insufficient*. That is *likely deny*, and 3 of 3 criteria match the gold labels. The criterion
card says why: arterial PO2 values of 85 to 97 mm Hg and an arterial saturation of 90% are above
the limits, and *"the only lower PO2 (44.09) is venous, not arterial"*. It cites the six lab results
and clause NCD 240.2 §B.1. "How the AI got here" shows the search ranks and the exact redacted facts
the model saw (aliases such as E95, dates such as "day -1", no names). In the decision panel the
Deny option is greyed out for the nurse, with the text "Only a physician can deny. Pend it and send
it to Dr. A. Okafor." The nurse pended with that explanation. Dr. Okafor denied with a reason and
asked for a qualifying arterial test, and the page then offered "Resubmit with new documentation".

```mermaid
flowchart LR
  A["Physician calls:<br/>why flagged?"] --> B["Nurse opens request #2"]
  B --> C["Criterion 1: not met<br/>cites 6 lab results<br/>+ NCD 240.2 §B.1"]
  C --> D{"Nurse may deny?"}
  D -- no --> E["Pend with the explanation"]
  E --> F["Dr. Okafor reviews"]
  F --> G["Deny + reason<br/>(audited)"]
  G --> H["Provider can resubmit<br/>with an arterial test"]
```

## S7. Compliance audit: who saw what, and can the log be trusted?

- **Who:** S. Patel, compliance officer.
- **Goal:** answer "who looked at these patients' requests?" and prove the log was not changed.
- **What good looks like:** only compliance can read the full log. Every view is recorded with the
  person and role. Changing or deleting a row is detected.

**What happened.**

| Step | Result |
|---|---|
| Nurse, physician, intake open the full audit log | 403 for all three (reviewers can read one request's trail) |
| Nurse runs chain verification | 403 |
| Compliance reads the log | 30 events; views by Maya Chen (intake) 5, J. Rivera (nurse) 1, Dr. Okafor (physician) 1 |
| Compliance verifies the chain | valid, 30 events, head hash noted |
| Someone edits the actor of a decision row in the database | **invalid, broken at event 21** |
| The newest row is deleted, plain verify | still "valid", which is the known limit of a hash chain |
| The same, checked against the head hash noted earlier | **invalid: "the pinned head hash is not in the chain"** |
| In the web app, compliance pastes the noted hash and clicks Check | "That hash is in the chain: nothing after it was removed." |

No patient name appears in any of the 39 audit events or in the server logs. The audit stores the
synthetic patient id, codes, hashes and the reviewer's reason.

## S8. The payer changed the CPAP policy mid-month

- **Who:** J. Rivera, RN.
- **Goal:** on 15 December the payer publishes version 4 of the CPAP policy, which lowers the AHI
  threshold from 15 to 10 events per hour. Two CPAP requests are open, and both were reviewed on
  version 3.
- **What good looks like:** open requests say that the policy changed and offer a re-run on the new
  text. The audit records both versions. Decided requests are left alone.

**What happened.** After the new policy file was deployed (the API restarted), request #4 showed
"The payer policy changed after this review: version 3 then, version 4 now (effective
12/15/2026)". The re-run used version 4 and the audit event records the previous version (3) and
the new one (4). The decided oxygen request #3 was not flagged.

But the re-run still asked "Is the AHI at least **15** events per hour?". The new clause text was
retrieved and cited, but the question comes from the hand-written checklist in `criteria.py`, and
nobody had updated it. **Bug 3, fixed:** each checklist now records the policy edition it was
written from. When the policy in force differs, every request of that service shows "The criterion
checklist is older than the policy" and asks the clinical policy team to update it. A test fails
when a policy file changes and the checklist pin does not.

```mermaid
flowchart TD
  A["Payer publishes<br/>CPAP v4 (AHI 10)"] --> B["New policy file deployed"]
  B --> C{"Open request reviewed<br/>on v3?"}
  C -- yes --> D["Banner: policy changed<br/>+ Run the review again"]
  C -- "no (decided)" --> E["Left alone"]
  D --> F["Re-run on v4<br/>audit: v3 to v4"]
  B --> G{"Checklist written<br/>for v4?"}
  G -- no --> H["Banner: checklist older<br/>than the policy"]
  H --> I["Policy team updates<br/>criteria.py + pin"]
```

---

## How the runs were done

- API on port 8103 with its own SQLite file and a copy of the data, so the real data was never
  changed. S8 edited only the copy. Web app on port 3103 (Next.js dev server). Chrome for the UI.
- Real Claude: `CLAIMPILOT_LLM_PROVIDER=claude_code`, model `opus`, about 24 CLI calls in total.
  The login token was read into the server process only.
- Every step was logged as JSON lines (status, seconds, recommendation, criterion statuses, gold
  labels). The log stays outside the repository because it holds local paths.
