"use client";

import { RotateCw, ShieldAlert, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import AuditTable from "@/components/AuditTable";
import { EmptyState, ErrorState, LoadingRows, PageHeader } from "@/components/States";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { api, type AuditEvent, type AuditVerify } from "@/lib/api";

export default function AuditPage() {
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [verify, setVerify] = useState<AuditVerify | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchAll = useCallback(() => {
    Promise.all([api.audit(undefined, 1000), api.auditVerify()])
      .then(([ev, v]) => {
        setEvents(ev);
        setVerify(v);
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);
  useEffect(fetchAll, [fetchAll]);
  const load = () => {
    setError(null);
    setLoading(true);
    fetchAll();
  };

  return (
    <>
      <PageHeader
        title="Audit log"
        description="Every submission, view, AI recommendation and reviewer decision, newest first. Each event stores the hash of the one before it, so editing or deleting any row breaks verification from that point on."
        actions={
          <Button variant="secondary" onClick={load} disabled={loading}>
            <RotateCw aria-hidden="true" className={loading ? "animate-spin" : undefined} /> Refresh
          </Button>
        }
      />

      {error && <ErrorState title="Couldn't load the audit log" message={error} onRetry={load} />}

      {verify && (
        <Alert
          tone={verify.valid ? "success" : "danger"}
          role="status"
          className="mb-6"
          icon={verify.valid ? <ShieldCheck aria-hidden="true" /> : <ShieldAlert aria-hidden="true" />}
          title={verify.valid ? "Chain verified" : "Chain broken: the log has been altered"}
        >
          {verify.valid
            ? `All ${verify.events_checked} events are intact.`
            : `Verification fails at event #${verify.broken_at_event_id} (${verify.events_checked} events checked before it).`}
        </Alert>
      )}

      {!events && !error && <LoadingRows label="Loading audit events" />}
      {events && events.length === 0 && (
        <EmptyState title="No events yet">Events appear here as soon as a request is submitted.</EmptyState>
      )}
      {events && events.length > 0 && (
        <Card>
          <CardContent className="py-2">
            <AuditTable events={events} />
          </CardContent>
        </Card>
      )}
    </>
  );
}
