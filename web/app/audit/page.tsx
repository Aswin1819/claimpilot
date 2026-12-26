"use client";

import { Pin, RotateCw, ShieldAlert, ShieldCheck } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useState } from "react";
import AuditTable from "@/components/AuditTable";
import { EmptyState, ErrorState, LoadingRows, PageHeader } from "@/components/States";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/field";
import { api, type AuditEvent, type AuditVerify } from "@/lib/api";
import { CAN, useCurrentUser } from "@/lib/identity";

export default function AuditPage() {
  const user = useCurrentUser();
  if (!CAN.readFullAudit(user.role))
    return (
      <>
        <PageHeader title="Audit log" />
        <Alert tone="info" title="Compliance only">
          You are signed in as {user.name} ({user.title.toLowerCase()}). The full log shows every person&apos;s
          activity, so only compliance reads it. Each request page shows that request&apos;s own trail to reviewers.
        </Alert>
      </>
    );
  return <FullAuditLog />;
}

function FullAuditLog() {
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [verify, setVerify] = useState<AuditVerify | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [pin, setPin] = useState("");
  const [pinResult, setPinResult] = useState<AuditVerify | null>(null);

  async function checkPin(e: FormEvent) {
    e.preventDefault();
    try {
      setPinResult(await api.auditVerify(pin.trim()));
    } catch (err) {
      setError((err as Error).message);
    }
  }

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
          <p className="mt-1 text-xs">
            Latest hash: <code className="font-mono break-all">{verify.head_hash}</code>
          </p>
        </Alert>
      )}

      {verify && (
        <Card className="mb-6">
          <CardContent className="py-4">
            <form onSubmit={checkPin} className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <div className="flex-1">
                <Field
                  label="Check a hash you wrote down earlier"
                  htmlFor="pin"
                  hint="A chain whose newest events were cut off still verifies. Keep the latest hash somewhere outside this database (a ticket, an email); if it is ever missing from the chain, events were removed."
                >
                  <Input
                    id="pin"
                    value={pin}
                    maxLength={64}
                    pattern="[0-9a-f]{64}"
                    placeholder="64 hex characters"
                    onChange={(e) => {
                      setPin(e.target.value);
                      setPinResult(null);
                    }}
                    className="font-mono"
                  />
                </Field>
              </div>
              <Button type="submit" variant="secondary" disabled={pin.trim().length !== 64}>
                <Pin aria-hidden="true" /> Check
              </Button>
            </form>
            {pinResult && (
              <Alert tone={pinResult.valid ? "success" : "danger"} role="status" className="mt-3">
                {pinResult.valid ? "That hash is in the chain: nothing after it was removed." : pinResult.problem}
              </Alert>
            )}
          </CardContent>
        </Card>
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
