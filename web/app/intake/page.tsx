"use client";

import { ListChecks, Loader2, Send, UserRound } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, Suspense, useCallback, useEffect, useState } from "react";
import { ErrorState, PageHeader } from "@/components/States";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { RadioCard, RadioGroup } from "@/components/ui/radio-group";
import { Skeleton } from "@/components/ui/skeleton";
import {
  api,
  ApiError,
  MIN_REASON_LENGTH,
  openDuplicateId,
  type Patient,
  type PatientSummary,
  type Priority,
  type Service,
} from "@/lib/api";
import { capitalize, todayISO } from "@/lib/format";
import { CAN, useCurrentUser } from "@/lib/identity";

// useSearchParams() needs a Suspense boundary so the rest of the page can still be pre-rendered.
export default function IntakePage() {
  return (
    <Suspense>
      <IntakeForm />
    </Suspense>
  );
}

function IntakeForm() {
  const router = useRouter(); // client-side navigation after submit
  const params = useSearchParams(); // ?resubmit=7&patient=…&service=… from a denied request
  const resubmitOf = Number(params.get("resubmit")) || null;
  const user = useCurrentUser();

  const [patients, setPatients] = useState<Patient[] | null>(null);
  const [services, setServices] = useState<Service[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [patientId, setPatientId] = useState(params.get("patient") ?? "");
  const [serviceKey, setServiceKey] = useState(params.get("service") ?? "");
  const [priority, setPriority] = useState<Priority>("standard");
  const [expediteReason, setExpediteReason] = useState("");
  const [duplicateOf, setDuplicateOf] = useState<number | null>(null);
  const [requestDate, setRequestDate] = useState(todayISO());
  const [serviceDate, setServiceDate] = useState("");
  const [notes, setNotes] = useState("");

  // Keyed by patient id, so a summary or error for a previously chosen patient is simply ignored.
  const [summaryState, setSummaryState] = useState<{ id: string; data?: PatientSummary; error?: string } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const fetchLists = useCallback(() => {
    Promise.all([api.patients(), api.services()])
      .then(([p, s]) => {
        setPatients([...p].sort((a, b) => a.name.localeCompare(b.name)));
        setServices(s);
      })
      .catch((e: Error) => setLoadError(e.message));
  }, []);
  useEffect(fetchLists, [fetchLists]);
  const loadLists = () => {
    setLoadError(null);
    fetchLists();
  };

  // Fetch the summary when the patient changes; `cancelled` drops stale responses.
  useEffect(() => {
    if (!patientId) return;
    let cancelled = false;
    api
      .patientSummary(patientId)
      .then((data) => !cancelled && setSummaryState({ id: patientId, data }))
      .catch((e: Error) => !cancelled && setSummaryState({ id: patientId, error: e.message }));
    return () => {
      cancelled = true;
    };
  }, [patientId]);
  const current = summaryState?.id === patientId ? summaryState : null;
  const summary = current?.data ?? null;
  const summaryError = current?.error ?? null;

  const service = services?.find((s) => s.service === serviceKey);
  const listsReady = patients !== null && services !== null;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setSubmitError(null);
    setDuplicateOf(null);
    try {
      const created = await api.createRequest({
        patient_id: patientId,
        service: serviceKey,
        request_date: requestDate || undefined,
        service_date: serviceDate || undefined,
        notes,
        priority,
        expedite_reason: priority === "expedited" ? expediteReason : undefined,
        resubmission_of: resubmitOf ?? undefined,
      });
      router.push(`/requests/${created.id}`);
    } catch (err) {
      const msg = (err as Error).message;
      setSubmitError(msg);
      if (err instanceof ApiError && err.status === 409) setDuplicateOf(openDuplicateId(msg));
      setSubmitting(false);
    }
  }

  if (loadError)
    return <ErrorState title="Couldn't load patients and services" message={loadError} onRetry={loadLists} />;

  if (!CAN.submit(user.role))
    return (
      <>
        <PageHeader title="New prior-authorization request" />
        <Alert tone="info" title="Read only for your role">
          You are signed in as {user.name} ({user.title.toLowerCase()}). Intake coordinators, nurses and physicians
          submit requests.
        </Alert>
      </>
    );

  const expediteShort = priority === "expedited" && expediteReason.trim().length < MIN_REASON_LENGTH;

  return (
    <>
      <PageHeader
        title="New prior-authorization request"
        description="Choose a patient and a service. Submitting runs the AI review against the CMS coverage policy for that service; it takes a few seconds per criterion."
      />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader>
            <CardTitle>Request details</CardTitle>
            <CardDescription>All patients are synthetic (Synthea). Nothing here is a real person.</CardDescription>
          </CardHeader>
          <CardContent>
            <form className="flex flex-col gap-6" onSubmit={onSubmit} aria-busy={submitting}>
              {resubmitOf && (
                <Alert tone="info" title={`Resubmission of denied request #${resubmitOf}`}>
                  The reviewer will see the earlier denial and its reason next to the new review. Add what changed in
                  the notes.
                </Alert>
              )}
              <Field
                label="Patient"
                htmlFor="patient"
                hint={listsReady ? `${patients.length} synthetic patients` : undefined}
              >
                {listsReady ? (
                  <Select
                    id="patient"
                    value={patientId}
                    onChange={(e) => setPatientId(e.target.value)}
                    required
                    disabled={submitting}
                  >
                    <option value="">Select a patient…</option>
                    {patients.map((p) => (
                      <option key={p.patient_id} value={p.patient_id}>
                        {p.name} · {capitalize(p.gender)} · born {p.birth_date}
                      </option>
                    ))}
                  </Select>
                ) : (
                  <Skeleton className="h-10 w-full" />
                )}
              </Field>

              <Field label="Service requested" htmlFor="service">
                {listsReady ? (
                  <Select
                    id="service"
                    value={serviceKey}
                    onChange={(e) => setServiceKey(e.target.value)}
                    required
                    disabled={submitting}
                  >
                    <option value="">Select a service…</option>
                    {services.map((s) => (
                      <option key={s.service} value={s.service}>
                        {s.label} (code {s.code})
                      </option>
                    ))}
                  </Select>
                ) : (
                  <Skeleton className="h-10 w-full" />
                )}
              </Field>

              <Field
                label="Request date"
                htmlFor="date"
                hint="Defaults to today. The review only uses records dated on or before this day."
              >
                <Input
                  id="date"
                  type="date"
                  max={todayISO()}
                  value={requestDate}
                  onChange={(e) => setRequestDate(e.target.value)}
                  required
                  disabled={submitting}
                />
              </Field>

              <Field
                label="Planned date of service"
                htmlFor="service-date"
                hint="Optional; defaults to the request date. The payer policy edition in force on this day applies."
              >
                <Input
                  id="service-date"
                  type="date"
                  min={requestDate || undefined}
                  value={serviceDate}
                  onChange={(e) => setServiceDate(e.target.value)}
                  disabled={submitting}
                />
              </Field>

              <fieldset className="flex flex-col gap-2">
                <legend className="mb-2 text-sm font-medium">Priority</legend>
                <RadioGroup
                  value={priority}
                  onValueChange={(v) => setPriority(v as Priority)}
                  aria-label="Priority"
                  className="sm:grid-cols-2"
                >
                  <RadioCard value="standard" disabled={submitting}>
                    <span className="font-medium">Standard</span>
                    <span className="text-muted-foreground block">Decision due within 7 days.</span>
                  </RadioCard>
                  <RadioCard value="expedited" disabled={submitting}>
                    <span className="font-medium">Expedited</span>
                    <span className="text-muted-foreground block">
                      Waiting could seriously harm the patient. Decision due within 72 hours.
                    </span>
                  </RadioCard>
                </RadioGroup>
              </fieldset>

              {priority === "expedited" && (
                <Field
                  label="Why it cannot wait"
                  htmlFor="expedite"
                  hintId="expedite-hint"
                  hint={`Required for an expedited request, at least ${MIN_REASON_LENGTH} characters. ${expediteReason.trim().length}/${MIN_REASON_LENGTH}`}
                >
                  <Textarea
                    id="expedite"
                    value={expediteReason}
                    maxLength={1000}
                    aria-describedby="expedite-hint"
                    aria-required
                    placeholder="e.g. Discharged yesterday on oxygen; resting SpO2 86% on room air."
                    onChange={(e) => setExpediteReason(e.target.value)}
                    disabled={submitting}
                  />
                </Field>
              )}

              <Field
                label="Notes for the reviewer"
                htmlFor="notes"
                extra={<span className="text-muted-foreground text-xs">Optional · {notes.length}/2000</span>}
                hint="Notes are stored with the request. They are not sent to the AI."
              >
                <Textarea
                  id="notes"
                  value={notes}
                  maxLength={2000}
                  onChange={(e) => setNotes(e.target.value)}
                  disabled={submitting}
                />
              </Field>

              {submitError && (
                <Alert
                  tone={duplicateOf ? "warning" : "danger"}
                  role="alert"
                  title={duplicateOf ? "This request is already open" : "The request was not reviewed"}
                >
                  {submitError}
                  {duplicateOf && (
                    <>
                      {" "}
                      <Link href={`/requests/${duplicateOf}`} className="text-primary font-medium underline">
                        Open request #{duplicateOf}
                      </Link>
                    </>
                  )}
                </Alert>
              )}

              {submitting ? (
                <Alert
                  tone="info"
                  role="status"
                  aria-live="polite"
                  icon={<Loader2 className="animate-spin" aria-hidden="true" />}
                  title="Running the AI review"
                >
                  Finding the relevant policy clauses and patient records, then checking each criterion. With real
                  Claude this takes about 20 seconds.
                </Alert>
              ) : (
                <Button type="submit" className="self-start" disabled={!patientId || !serviceKey || expediteShort}>
                  <Send aria-hidden="true" /> Submit for AI review
                </Button>
              )}
            </form>
          </CardContent>
        </Card>

        <div className="flex flex-col gap-6">
          <Card aria-labelledby="crit-h">
            <CardHeader>
              <CardTitle id="crit-h" className="flex items-center gap-2">
                <ListChecks className="text-primary size-4" aria-hidden="true" /> Criteria the AI will check
              </CardTitle>
              {service && (
                <CardDescription>
                  {service.label} · code <span className="font-mono">{service.code}</span> · CMS NCD {service.ncd}
                </CardDescription>
              )}
            </CardHeader>
            <CardContent>
              {service ? (
                <ol className="space-y-4">
                  {service.criteria.map((c, n) => (
                    <li key={c.id} className="flex gap-3">
                      <span className="bg-primary-soft text-primary-soft-foreground flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold">
                        {n + 1}
                      </span>
                      <div>
                        <p className="text-sm font-medium">{c.title}</p>
                        <p className="text-muted-foreground text-sm">{c.question}</p>
                      </div>
                    </li>
                  ))}
                </ol>
              ) : (
                <p className="text-muted-foreground text-sm">Choose a service to see its coverage checklist.</p>
              )}
            </CardContent>
          </Card>

          <Card aria-labelledby="pt-h" aria-live="polite">
            <CardHeader>
              <CardTitle id="pt-h" className="flex items-center gap-2">
                <UserRound className="text-primary size-4" aria-hidden="true" /> Patient summary
              </CardTitle>
            </CardHeader>
            <CardContent>
              {!patientId && (
                <p className="text-muted-foreground text-sm">
                  Choose a patient to see the key facts from their record.
                </p>
              )}
              {patientId && !summary && !summaryError && (
                <div className="space-y-2" role="status" aria-label="Loading patient summary">
                  <Skeleton className="h-4 w-1/2" />
                  <Skeleton className="h-4 w-2/3" />
                  <Skeleton className="h-4 w-1/3" />
                </div>
              )}
              {summaryError && <Alert tone="danger">{summaryError}</Alert>}
              {summary && (
                <div className="space-y-4 text-sm">
                  <dl className="grid grid-cols-[6rem_1fr] gap-x-4 gap-y-1">
                    <dt className="text-muted-foreground">Name</dt>
                    <dd className="font-medium">{summary.name}</dd>
                    <dt className="text-muted-foreground">Sex</dt>
                    <dd>{capitalize(summary.gender)}</dd>
                    <dt className="text-muted-foreground">Born</dt>
                    <dd>{summary.birth_date}</dd>
                  </dl>
                  <div>
                    <h3 className="text-muted-foreground mb-2 text-xs font-semibold tracking-wide uppercase">
                      Latest measurements
                    </h3>
                    {summary.key_observations.length ? (
                      <ul className="space-y-1">
                        {summary.key_observations.map((o) => (
                          <li key={o.text}>
                            {o.text} <span className="text-muted-foreground text-xs">({o.date})</span>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="text-muted-foreground">None recorded.</p>
                    )}
                  </div>
                  <div>
                    <h3 className="text-muted-foreground mb-2 text-xs font-semibold tracking-wide uppercase">
                      Active conditions
                    </h3>
                    {summary.active_conditions.length ? (
                      <ul className="flex flex-wrap gap-2">
                        {summary.active_conditions.map((c) => (
                          <li key={c} className="bg-surface-muted rounded-md px-2 py-1 text-xs">
                            {c.replace(/^Diagnosis: /, "").replace(/ \(status: active\)$/, "")}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="text-muted-foreground">None recorded.</p>
                    )}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </>
  );
}
