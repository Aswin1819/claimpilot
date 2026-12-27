"use client";

// Dynamic route: the folder name [id] makes /requests/7 render this page with params.id === "7".
import { ArrowLeft, ExternalLink, Loader2, RefreshCw, Repeat, ScrollText } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import AuditTable from "@/components/AuditTable";
import { DueBadge, PriorityBadge, RecBadge, RequestStatusBadge } from "@/components/Badges";
import CriterionCard from "@/components/CriterionCard";
import ReviewerPanel from "@/components/ReviewerPanel";
import { ErrorState } from "@/components/States";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { type AuditEvent, api, type PriorAuthRequest } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { CAN, useCurrentUser } from "@/lib/identity";

function BackLink() {
  return (
    <Button asChild variant="link" size="sm" className="mb-4">
      <Link href="/">
        <ArrowLeft aria-hidden="true" /> Work queue
      </Link>
    </Button>
  );
}

export default function ReviewPage() {
  const { id } = useParams<{ id: string }>();
  const [req, setReq] = useState<PriorAuthRequest | null>(null);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [rerunning, setRerunning] = useState(false);
  const [rerunError, setRerunError] = useState<string | null>(null);
  const user = useCurrentUser();

  const loadAudit = useCallback(() => {
    if (!CAN.readRequestAudit(user.role)) return setAudit([]);
    api
      .audit(id)
      .then(setAudit)
      .catch(() => setAudit([]));
  }, [id, user.role]);

  async function rerun() {
    setRerunning(true);
    setRerunError(null);
    try {
      setReq(await api.rereview(id));
      loadAudit();
    } catch (e) {
      setRerunError((e as Error).message);
    } finally {
      setRerunning(false);
    }
  }

  // Each GET /api/requests/{id} writes a "request.viewed" audit event. React Strict Mode runs
  // effects twice in development; the ref keeps that from logging two views per page load.
  const fetchedFor = useRef<string | null>(null);
  const load = useCallback(() => {
    setError(null);
    api
      .request(id)
      .then((r) => {
        setReq(r);
        loadAudit(); // after the view is logged, so the trail includes it
      })
      .catch((e: Error) => setError(e.message));
  }, [id, loadAudit]);
  useEffect(() => {
    if (fetchedFor.current === id) return;
    fetchedFor.current = id;
    load();
  }, [id, load]);

  if (error)
    return (
      <>
        <BackLink />
        <ErrorState title={`Couldn't open request #${id}`} message={error} onRetry={load} />
      </>
    );

  if (!req)
    return (
      <div role="status" aria-label={`Loading request ${id}`} className="space-y-4">
        <Skeleton className="h-6 w-32" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-48 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    );

  const result = req.result;
  const policyChanged = req.policy_status?.changed ?? false;
  const canRerun =
    CAN.rerun(user.role) && req.status !== "decided" && (policyChanged || req.status === "review_failed");
  const lastFinal = [...req.decisions].reverse().find((d) => d.decision !== "pend");
  const canResubmit = req.status === "decided" && lastFinal?.decision === "deny" && CAN.submit(user.role);
  const counts = result
    ? {
        met: result.criteria.filter((c) => c.status === "met").length,
        not_met: result.criteria.filter((c) => c.status === "not_met").length,
        insufficient: result.criteria.filter((c) => c.status === "insufficient").length,
      }
    : null;

  return (
    <>
      <BackLink />

      {/* ------------------------------------------------ summary */}
      <Card aria-labelledby="req-h" className="mb-6">
        <div className="flex flex-col gap-4 px-6 py-6 md:flex-row md:items-start md:justify-between">
          <div className="min-w-0 space-y-1">
            <p className="text-muted-foreground font-mono text-xs">Request #{req.id}</p>
            <h1 id="req-h" className="text-2xl font-semibold tracking-tight">
              {req.service_label}
            </h1>
            <p className="text-muted-foreground text-sm">
              {req.patient_name} · requested on {req.request_date}
              {req.service_date && req.service_date !== req.request_date && ` · service on ${req.service_date}`} ·
              submitted by {req.submitted_by}, {fmtDateTime(req.created_at)}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 md:justify-end">
            <PriorityBadge priority={req.priority} />
            <DueBadge req={req} />
            <RecBadge rec={req.recommendation} large />
            <RequestStatusBadge status={req.status} />
          </div>
        </div>
        {req.priority === "expedited" && req.expedite_reason && (
          <div className="border-border border-t px-6 py-4 text-sm">
            <p className="text-muted-foreground text-xs">Why it is expedited</p>
            <p>{req.expedite_reason}</p>
          </div>
        )}
        {result && counts && (
          <div className="border-border grid gap-4 border-t px-6 py-4 text-sm sm:grid-cols-3">
            <div>
              <p className="text-muted-foreground text-xs">Criteria</p>
              <p className="font-medium">
                <span className="text-success">{counts.met} met</span> ·{" "}
                <span className="text-danger">{counts.not_met} not met</span> ·{" "}
                <span className="text-warning">{counts.insufficient} need evidence</span>
              </p>
            </div>
            <div>
              <p className="text-muted-foreground text-xs">Coverage policy</p>
              <a
                href={result.policy.url}
                target="_blank"
                rel="noreferrer"
                className="text-primary inline-flex items-center gap-1 font-medium underline-offset-4 hover:underline"
              >
                NCD {result.policy.id}
                <ExternalLink className="size-3.5" aria-hidden="true" />
                <span className="sr-only"> (opens CMS.gov in a new tab)</span>
              </a>
              <p className="text-muted-foreground text-xs">
                {result.policy.title}
                {result.policy.version && ` · version ${result.policy.version}`}
              </p>
            </div>
            <div>
              <p className="text-muted-foreground text-xs">AI run</p>
              <p className="font-mono text-xs">{result.judge}</p>
              <p className="text-muted-foreground text-xs">
                {result.facts_considered} record entries searched · {(result.latency_ms / 1000).toFixed(1)} s
                {req.reviews && req.reviews.length > 1 && ` · review ${req.reviews.length} of ${req.reviews.length}`}
              </p>
            </div>
          </div>
        )}
        {req.notes && (
          <div className="border-border border-t px-6 py-4 text-sm">
            <p className="text-muted-foreground text-xs">Notes from intake</p>
            <p>{req.notes}</p>
          </div>
        )}
      </Card>

      {req.previous_request && (
        <Alert tone="info" title={`Resubmission of request #${req.previous_request.id}`} className="mb-6">
          {req.previous_request.decision === "deny" ? "Denied" : "Decided"}
          {req.previous_request.reviewer && ` by ${req.previous_request.reviewer}`}
          {req.previous_request.decided_at && ` on ${fmtDateTime(req.previous_request.decided_at)}`}
          {req.previous_request.reason && `: “${req.previous_request.reason}”`} Check that the new documentation answers
          that reason.{" "}
          <Link href={`/requests/${req.previous_request.id}`} className="text-primary font-medium underline">
            Open request #{req.previous_request.id}
          </Link>
        </Alert>
      )}

      {(policyChanged || req.status === "review_failed") && (
        <Alert
          tone={req.status === "review_failed" ? "danger" : "warning"}
          title={req.status === "review_failed" ? "The AI review failed" : "The payer policy changed after this review"}
          className="mb-6"
        >
          {req.status === "review_failed" ? (
            <p>
              The model could not be reached or the review failed (see the audit trail). Run it again, or decide from
              the record yourself.
            </p>
          ) : (
            <p>
              The AI checked this request against version {req.policy_status?.reviewed_with.version || "?"} of the
              policy, but version {req.policy_status?.current.version || "?"}
              {req.policy_status?.current.effective_date &&
                ` (effective ${req.policy_status.current.effective_date})`}{" "}
              applies to its date of service ({req.policy_status?.service_date}). Run the review again on that edition
              before deciding.
            </p>
          )}
          {canRerun && (
            <Button size="sm" variant="secondary" className="mt-3" onClick={rerun} disabled={rerunning}>
              {rerunning ? <Loader2 className="animate-spin" aria-hidden="true" /> : <RefreshCw aria-hidden="true" />}
              {rerunning ? "Running the review…" : "Run the review again"}
            </Button>
          )}
          {rerunError && <p className="text-danger mt-2 font-medium">{rerunError}</p>}
        </Alert>
      )}

      {req.policy_status?.newer_edition && !policyChanged && (
        <Alert tone="info" title="A newer policy edition exists" className="mb-6">
          <p>
            Version {req.policy_status.newer_edition.version} takes effect on{" "}
            {req.policy_status.newer_edition.effective_date}, after this request&apos;s date of service (
            {req.policy_status.service_date}). This request is judged under version {req.policy_status.current.version},
            the edition in force on that day.
          </p>
        </Alert>
      )}

      {req.policy_status?.in_force_on_service_date === false && (
        <Alert tone="info" title="The policy edition of that day is not on file" className="mb-6">
          <p>
            The date of service is older than every edition ClaimPilot holds, so the earliest one (version{" "}
            {req.policy_status.current.version}, effective {req.policy_status.current.effective_date}) was used. Check
            the payer&apos;s archive if the rules changed since.
          </p>
        </Alert>
      )}

      {req.policy_status?.checklist_outdated && (
        <Alert tone="warning" title="The criterion checklist is older than the policy" className="mb-6">
          <p>
            The checklist below was written from version {req.policy_status.checklist_written_for?.version || "?"} of
            the policy, and version {req.policy_status.current.version || "?"} applies to this request. Thresholds in
            the questions may be out of date. Check each criterion against the cited policy text, and ask the clinical
            policy team to update the checklist.
          </p>
        </Alert>
      )}

      {canResubmit && (
        <Alert tone="info" title="This request was denied" className="mb-6">
          <p>If the provider sends new documentation, submit it as a resubmission so the reviewer sees this denial.</p>
          <Button asChild size="sm" variant="secondary" className="mt-3">
            <Link href={`/intake?resubmit=${req.id}&patient=${req.patient_id}&service=${req.service}`}>
              <Repeat aria-hidden="true" /> Resubmit with new documentation
            </Link>
          </Button>
        </Alert>
      )}

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_24rem]">
        {/* ------------------------------------------------ checklist */}
        <section aria-labelledby="crit-h" className="min-w-0 space-y-4">
          <div>
            <h2 id="crit-h" className="text-lg font-semibold">
              Criterion checklist
            </h2>
            <p className="text-muted-foreground text-sm">
              Each criterion of the policy, checked on its own. Compare the cited patient record with the cited policy
              clause before you decide.
            </p>
          </div>
          {result ? (
            result.criteria.map((c, n) => <CriterionCard key={c.criterion_id} c={c} index={n} />)
          ) : (
            <Alert
              tone={req.status === "review_failed" ? "danger" : "warning"}
              title="No AI recommendation for this request"
            >
              {req.status === "review_failed"
                ? "The AI review failed (see the audit trail). You can still review the record yourself and decide."
                : "The review has not produced a result."}
            </Alert>
          )}
          {result?.disclaimer && <p className="text-muted-foreground text-xs">{result.disclaimer}</p>}
        </section>

        {/* ------------------------------------------------ decision + audit */}
        <div className="flex min-w-0 flex-col gap-6 xl:sticky xl:top-24 xl:self-start">
          <ReviewerPanel
            req={req}
            onDecided={(updated) => {
              setReq(updated);
              loadAudit();
            }}
          />
          {CAN.readRequestAudit(user.role) && (
            <Card aria-labelledby="audit-h">
              <CardHeader>
                <CardTitle id="audit-h" className="flex items-center gap-2">
                  <ScrollText className="text-primary size-4" aria-hidden="true" /> Audit trail
                </CardTitle>
              </CardHeader>
              <CardContent className="py-2">
                <AuditTable events={audit} showRequest={false} />
              </CardContent>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
