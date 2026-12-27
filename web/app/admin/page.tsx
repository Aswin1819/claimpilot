"use client";
// Administrator page: the policy editions on file, and a button that reads the policy files again
// after a payer publishes a new edition (no restart). The API deletes policy chunks that no edition
// contains any more and writes a `policy.reloaded` audit event.
import { RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ErrorState, LoadingRows, PageHeader } from "@/components/States";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api, type PolicyReload, type Service } from "@/lib/api";
import { CAN, useCurrentUser } from "@/lib/identity";

export default function AdminPage() {
  const user = useCurrentUser();
  const [services, setServices] = useState<Service[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<PolicyReload | null>(null);

  const load = useCallback(() => {
    api
      .services()
      .then(setServices)
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  async function reload() {
    setBusy(true);
    setResult(null);
    setError(null);
    try {
      setResult(await api.reloadPolicies());
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!CAN.managePolicies(user.role))
    return (
      <>
        <PageHeader title="Policy editions" />
        <Alert tone="info" title="Administrators only">
          Loading new policy editions changes how every later request is reviewed, so only the administrator does it.
        </Alert>
      </>
    );

  return (
    <>
      <PageHeader
        title="Policy editions"
        description="Every edition of each payer policy stays on file. A request is reviewed under the edition in force on its date of service."
      />
      <div className="mb-6 flex flex-wrap items-center gap-3">
        <Button onClick={reload} disabled={busy}>
          <RefreshCw className={busy ? "animate-spin" : undefined} aria-hidden="true" />
          {busy ? "Reading the policy files…" : "Reload policy files"}
        </Button>
        <p className="text-muted-foreground text-sm">
          Add the payer&apos;s new edition as a file under data/policies, then reload.
        </p>
      </div>
      {result && (
        <Alert tone="success" role="status" title="Policies reloaded" className="mb-6">
          {result.chunks_added} new clause(s) indexed; {result.chunks_removed} clause(s) that no edition contains any
          more were removed from the search table. The reload is in the audit log.
        </Alert>
      )}
      {error && (
        <ErrorState
          message={error}
          onRetry={() => {
            setError(null);
            load();
          }}
        />
      )}
      {!services && !error && <LoadingRows rows={4} label="Loading policies" />}
      <div className="grid gap-4 md:grid-cols-2">
        {services?.map((s) => (
          <Card key={s.service}>
            <CardHeader>
              <CardTitle className="text-base">{s.label}</CardTitle>
            </CardHeader>
            <CardContent>
              <table className="w-full text-sm">
                <caption className="sr-only">Editions of the {s.label} policy</caption>
                <thead className="text-muted-foreground text-left text-xs">
                  <tr>
                    <th scope="col" className="py-1 font-medium">
                      Version
                    </th>
                    <th scope="col" className="py-1 font-medium">
                      Effective
                    </th>
                    <th scope="col" className="py-1 font-medium">
                      Text hash
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {(s.editions ?? [s.policy_version]).map((e) => (
                    <tr key={e.content_sha256} className="border-border border-t">
                      <td className="py-1.5">
                        v{e.version}
                        {e.content_sha256 === s.policy_version.content_sha256 && (
                          <span className="text-primary ml-2 text-xs font-medium">in force today</span>
                        )}
                      </td>
                      <td className="py-1.5">{e.effective_date}</td>
                      <td className="text-muted-foreground py-1.5 font-mono text-xs">{e.content_sha256}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>
        ))}
      </div>
    </>
  );
}
