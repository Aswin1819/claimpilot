"use client";

import { Gavel, Loader2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Textarea } from "@/components/ui/field";
import { RadioCard, RadioGroup } from "@/components/ui/radio-group";
import { api, type Decision, MIN_REASON_LENGTH, type PriorAuthRequest, reasonRequired } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { CAN, useCurrentUser } from "@/lib/identity";
import { DecisionBadge, REC } from "./Badges";

const OPTIONS: { value: Decision; title: string; help: string }[] = [
  { value: "approve", title: "Approve", help: "The request meets the policy." },
  {
    value: "deny",
    title: "Deny",
    help: "The request does not meet the policy. Physicians only; a reason is always required.",
  },
  { value: "pend", title: "Pend", help: "Ask the provider for more documentation." },
];

/** The human decision form and history. The server enforces the reason rule; we explain it up front. */
export default function ReviewerPanel({
  req,
  onDecided,
}: {
  req: PriorAuthRequest;
  onDecided: (r: PriorAuthRequest) => void;
}) {
  const user = useCurrentUser();
  const [decision, setDecision] = useState<Decision | "">("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const need = decision ? reasonRequired(decision, req.recommendation) : null;
  const reasonLen = reason.trim().length;
  const reasonShort = need !== null && reasonLen < MIN_REASON_LENGTH;
  const finalized = req.status === "decided";
  const ownSubmission = req.submitted_by === user.id;
  const director = "the medical director";

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!decision) return;
    setBusy(true);
    setError(null);
    setSaved(null);
    try {
      const updated = await api.decide(req.id, { decision, reason });
      onDecided(updated);
      setSaved(
        (decision === "pend"
          ? "Request pended. It stays in the work queue."
          : "Decision recorded. This request is now closed.") +
          (updated.identifiers_removed
            ? " Patient identifiers (a name, record number or contact detail) were removed from your reason before it was saved."
            : ""),
      );
      setReason("");
      setDecision("");
    } catch (err) {
      setError((err as Error).message); // e.g. the API's 422 or 409 detail text
    } finally {
      setBusy(false);
    }
  }

  const aiText = req.recommendation ? REC[req.recommendation].text.toLowerCase() : "none";

  return (
    <Card aria-labelledby="rev-h" className="@container">
      <CardHeader>
        <CardTitle id="rev-h" className="flex items-center gap-2">
          <Gavel className="text-primary size-4" aria-hidden="true" /> Your decision
        </CardTitle>
        <CardDescription>
          The AI recommendation is advice only. You decide. Going against it, or denying, needs a written reason that is
          saved in the audit log.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {saved && (
          <Alert tone="success" role="status">
            {saved}
          </Alert>
        )}

        {finalized && saved ? null : finalized ? (
          <Alert tone="info" title="This request is closed">
            A final decision has been recorded. To change it, a supervisor would reopen the request (not part of this
            demo).
          </Alert>
        ) : !CAN.decide(user.role) ? (
          <Alert tone="info" title="Read only for your role">
            You are signed in as {user.name} ({user.title.toLowerCase()}). Only nurse reviewers and physicians record
            decisions.
          </Alert>
        ) : ownSubmission ? (
          <Alert tone="info" title="You submitted this request">
            Another reviewer must decide it, so no one approves their own work.
          </Alert>
        ) : (
          <form onSubmit={onSubmit} className="grid gap-6 @2xl:grid-cols-2">
            <div className="flex flex-col gap-6">
              <p className="text-sm">
                <span className="text-muted-foreground">Recorded as </span>
                <span className="font-medium">{user.name}</span>
                <span className="text-muted-foreground"> ({user.id})</span>
                <span className="text-muted-foreground">, {user.title.toLowerCase()}, in the audit log.</span>
              </p>
              <fieldset className="flex flex-col gap-2">
                <legend className="mb-2 text-sm font-medium">Decision</legend>
                <RadioGroup
                  value={decision}
                  onValueChange={(v) => {
                    setDecision(v as Decision);
                    setError(null);
                    setSaved(null);
                  }}
                  aria-label="Decision"
                  required
                >
                  {OPTIONS.map((o) => {
                    const agrees = req.recommendation
                      ? reasonRequired(o.value, req.recommendation) !== "override"
                      : false;
                    const blocked = o.value === "deny" && !CAN.deny(user.role);
                    return (
                      <RadioCard key={o.value} value={o.value} disabled={busy || blocked}>
                        <span className="flex flex-wrap items-center gap-2 font-medium">
                          {o.title}
                          {agrees && <Badge tone="accent">Matches AI</Badge>}
                        </span>
                        <span className="text-muted-foreground block">
                          {blocked ? `Only a physician can deny. Pend it and send it to ${director}.` : o.help}
                        </span>
                      </RadioCard>
                    );
                  })}
                </RadioGroup>
              </fieldset>
            </div>

            <div className="flex flex-col gap-4">
              <Field
                label="Reason"
                htmlFor="reason"
                hintId="reason-hint"
                extra={
                  need ? (
                    <Badge tone="warning">Required</Badge>
                  ) : (
                    <span className="text-muted-foreground text-xs">Optional</span>
                  )
                }
                hint={
                  <>
                    {need === "override" &&
                      `This goes against the AI recommendation (${aiText}). Explain why in at least ${MIN_REASON_LENGTH} characters.`}
                    {need === "deny" &&
                      `A denial always needs a written reason of at least ${MIN_REASON_LENGTH} characters.`}
                    {!need && decision && "This matches the AI recommendation, so a reason is optional."}
                    {!decision && "Choose a decision first."}
                    {need && ` ${reasonLen}/${MIN_REASON_LENGTH}`}
                    <span className="mt-1 block">
                      Do not write the patient&apos;s name, record number or contact details: they are removed before
                      saving.
                    </span>
                  </>
                }
              >
                <Textarea
                  id="reason"
                  className="min-h-40"
                  value={reason}
                  maxLength={4000}
                  aria-describedby="reason-hint"
                  aria-required={need ? true : undefined}
                  aria-invalid={reasonShort && reasonLen > 0 ? true : undefined}
                  placeholder="e.g. Sleep study from 3 Dec received by fax; AHI 22 meets §B.5."
                  onChange={(e) => {
                    setReason(e.target.value);
                    setError(null);
                  }}
                />
              </Field>
              {error && (
                <Alert tone="danger" role="alert" title="Not saved">
                  {error}
                </Alert>
              )}
              <Button type="submit" className="self-start" disabled={busy || !decision || reasonShort}>
                {busy ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Gavel aria-hidden="true" />}
                {busy ? "Saving…" : "Record decision"}
              </Button>
            </div>
          </form>
        )}

        <div>
          <h3 className="mb-2 text-sm font-semibold">Decision history</h3>
          {req.decisions.length === 0 ? (
            <p className="text-muted-foreground text-sm">No decisions yet.</p>
          ) : (
            <ul className="space-y-2">
              {req.decisions.map((d) => (
                <li key={d.id} className="border-border rounded-md border p-4 text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <DecisionBadge decision={d.decision} />
                    {d.overrides_ai && <Badge tone="warning">Overrode the AI</Badge>}
                    <span className="font-medium">{d.reviewer}</span>
                    <span className="text-muted-foreground text-xs">{fmtDateTime(d.created_at)}</span>
                  </div>
                  {d.reason && <p className="text-foreground mt-2">{d.reason}</p>}
                </li>
              ))}
            </ul>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
