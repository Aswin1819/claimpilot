"use client";

// Dynamic route: the folder name [id] makes /requests/7 render this page with params.id === "7".
import { ArrowLeft, ExternalLink, ScrollText } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import AuditTable from "@/components/AuditTable";
import { RecBadge, RequestStatusBadge } from "@/components/Badges";
import CriterionCard from "@/components/CriterionCard";
import ReviewerPanel from "@/components/ReviewerPanel";
import { ErrorState } from "@/components/States";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { type AuditEvent, api, type PriorAuthRequest } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";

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

  const loadAudit = useCallback(() => {
    api
      .audit(id)
      .then(setAudit)
      .catch(() => setAudit([]));
  }, [id]);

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
              {req.patient_name} · requested for {req.request_date} · submitted by {req.submitted_by},{" "}
              {fmtDateTime(req.created_at)}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 md:justify-end">
            <RecBadge rec={req.recommendation} large />
            <RequestStatusBadge status={req.status} />
          </div>
        </div>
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
              <p className="text-muted-foreground text-xs">{result.policy.title}</p>
            </div>
            <div>
              <p className="text-muted-foreground text-xs">AI run</p>
              <p className="font-mono text-xs">{result.judge}</p>
              <p className="text-muted-foreground text-xs">
                {result.facts_considered} record entries searched · {(result.latency_ms / 1000).toFixed(1)} s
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
        </div>
      </div>
    </>
  );
}
