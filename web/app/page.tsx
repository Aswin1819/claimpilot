"use client"; // Data is fetched in the browser (useEffect), so this page is a Client Component.

import { ChevronRight, FilePlus2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { DueBadge, PriorityBadge, RecBadge, RequestStatusBadge } from "@/components/Badges";
import { EmptyState, ErrorState, LoadingRows, PageHeader } from "@/components/States";
import { Button } from "@/components/ui/button";
import { api, type PriorAuthRequest } from "@/lib/api";
import { CAN, useCurrentUser } from "@/lib/identity";
import { cn } from "@/lib/utils";

type FilterKey = "open" | "all" | "decided";

const FILTERS: { key: FilterKey; label: string; match: (r: PriorAuthRequest) => boolean }[] = [
  { key: "open", label: "Needs a decision", match: (r) => r.status !== "decided" },
  { key: "all", label: "All", match: () => true },
  { key: "decided", label: "Decided", match: (r) => r.status === "decided" },
];

export default function QueuePage() {
  const [rows, setRows] = useState<PriorAuthRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<FilterKey>("open");
  const user = useCurrentUser();

  // State is only set in promise callbacks, never synchronously inside the effect.
  const fetchRows = useCallback(() => {
    api
      .requests()
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(fetchRows, [fetchRows]);
  const retry = () => {
    setError(null);
    setRows(null);
    fetchRows();
  };

  const matcher = (key: FilterKey) => FILTERS.find((f) => f.key === key)?.match ?? (() => true);
  const visible = rows?.filter(matcher(filter)) ?? [];
  const count = (key: FilterKey) => rows?.filter(matcher(key)).length ?? 0;

  return (
    <>
      <PageHeader
        title="Work queue"
        description="Open requests come first: expedited ones at the top, then by decision deadline. Open one to see the AI's criterion checklist with its evidence and policy citations, then record your decision."
        actions={
          CAN.submit(user.role) && (
            <Button asChild>
              <Link href="/intake">
                <FilePlus2 aria-hidden="true" /> New request
              </Link>
            </Button>
          )
        }
      />

      {error && <ErrorState title="Couldn't load the work queue" message={error} onRetry={retry} />}
      {!rows && !error && <LoadingRows label="Loading requests" />}

      {rows && rows.length === 0 && (
        <EmptyState
          title="No requests yet"
          action={
            <Button asChild>
              <Link href="/intake">
                <FilePlus2 aria-hidden="true" /> Submit the first request
              </Link>
            </Button>
          }
        >
          Submit a prior-authorization request and ClaimPilot checks it against the Medicare coverage policy, criterion
          by criterion.
        </EmptyState>
      )}

      {rows && rows.length > 0 && (
        <>
          <div
            role="group"
            aria-label="Filter requests"
            className="border-border bg-surface mb-4 inline-flex flex-wrap gap-1 rounded-md border p-1"
          >
            {FILTERS.map((f) => (
              <button
                key={f.key}
                type="button"
                aria-pressed={filter === f.key}
                onClick={() => setFilter(f.key)}
                className={cn(
                  "h-8 rounded px-3 text-sm font-medium transition-colors",
                  filter === f.key
                    ? "bg-primary text-primary-foreground"
                    : "text-muted-foreground hover:bg-surface-muted hover:text-foreground",
                )}
              >
                {f.label} <span className="ml-1 tabular-nums opacity-80">{count(f.key)}</span>
              </button>
            ))}
          </div>

          {visible.length === 0 ? (
            <EmptyState
              title={filter === "open" ? "All caught up" : "Nothing here"}
              action={
                <Button variant="secondary" onClick={() => setFilter("all")}>
                  Show all requests
                </Button>
              }
            >
              {filter === "open" ? "Every request has a final decision." : "No requests match this filter."}
            </EmptyState>
          ) : (
            <>
              {/* Table on wide screens */}
              <div className="border-border bg-surface hidden overflow-hidden rounded-lg border shadow-sm md:block">
                <table className="w-full text-sm">
                  <caption className="sr-only">Prior-authorization work queue</caption>
                  <thead className="bg-surface-muted text-muted-foreground text-left text-xs font-medium tracking-wide uppercase">
                    <tr>
                      <th scope="col" className="px-4 py-3">
                        Request
                      </th>
                      <th scope="col" className="px-4 py-3">
                        Patient
                      </th>
                      <th scope="col" className="px-4 py-3">
                        Service
                      </th>
                      <th scope="col" className="px-4 py-3">
                        AI recommendation
                      </th>
                      <th scope="col" className="px-4 py-3">
                        Status
                      </th>
                      <th scope="col" className="px-4 py-3">
                        <span className="sr-only">Open</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-border divide-y">
                    {visible.map((r) => (
                      <tr key={r.id} className="hover:bg-surface-muted/60 transition-colors">
                        <td className="px-4 py-3">
                          <div className="text-muted-foreground font-mono text-xs">#{r.id}</div>
                          <div className="text-muted-foreground text-xs whitespace-nowrap">{r.request_date}</div>
                        </td>
                        <td className="px-4 py-3 font-medium">{r.patient_name}</td>
                        <td className="px-4 py-3">{r.service_label}</td>
                        <td className="px-4 py-3">
                          <RecBadge rec={r.recommendation} />
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex flex-wrap gap-1.5">
                            <PriorityBadge priority={r.priority} />
                            <RequestStatusBadge status={r.status} />
                            <DueBadge req={r} />
                          </div>
                        </td>
                        <td className="px-4 py-3 text-right">
                          <Button asChild variant="secondary" size="sm">
                            <Link
                              href={`/requests/${r.id}`}
                              aria-label={`Review request ${r.id} for ${r.patient_name}`}
                            >
                              Review <ChevronRight aria-hidden="true" />
                            </Link>
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Cards on small screens */}
              <ul className="space-y-2 md:hidden">
                {visible.map((r) => (
                  <li key={r.id}>
                    <Link
                      href={`/requests/${r.id}`}
                      className="border-border bg-surface hover:bg-surface-muted block rounded-lg border p-4 shadow-sm transition-colors"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="font-medium">{r.patient_name}</p>
                          <p className="text-muted-foreground text-sm">{r.service_label}</p>
                        </div>
                        <span className="text-muted-foreground font-mono text-xs">#{r.id}</span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-2">
                        <PriorityBadge priority={r.priority} />
                        <RecBadge rec={r.recommendation} />
                        <RequestStatusBadge status={r.status} />
                        <DueBadge req={r} />
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </>
  );
}
