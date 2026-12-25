import Link from "next/link";
import { Badge, type BadgeProps } from "@/components/ui/badge";
import type { AuditEvent } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";

const ACTIONS: Record<string, { text: string; tone: NonNullable<BadgeProps["tone"]> }> = {
  "request.submitted": { text: "Request submitted", tone: "info" },
  "request.viewed": { text: "Record viewed", tone: "neutral" },
  "recommendation.created": { text: "AI recommendation", tone: "accent" },
  "reviewer.decision": { text: "Reviewer decision", tone: "success" },
  "reviewer.override": { text: "Override of AI", tone: "warning" },
  "llm.error": { text: "Model error", tone: "danger" },
  "llm.blocked_phi": { text: "Blocked by PHI guard", tone: "danger" },
  "review.failed": { text: "Review failed", tone: "danger" },
};

const KEY_LABELS: Record<string, string> = {
  decision: "Decision",
  ai_recommendation: "AI said",
  recommendation: "Recommendation",
  reason: "Reason",
  service: "Service",
  request_date: "Date",
  judge: "Model",
  criteria: "Criteria",
  error: "Error",
};
const human = (v: unknown) => String(v).replaceAll("_", " ");

/** One-line, readable summary of an event's details; the raw JSON stays one click away. */
function summarize(details: Record<string, unknown> | null): string {
  if (!details) return "";
  const parts: string[] = [];
  for (const [k, v] of Object.entries(details)) {
    if (k === "prompt_sha256" || v === null || v === "") continue;
    const label = KEY_LABELS[k] ?? k;
    const value =
      typeof v === "object"
        ? Object.entries(v as Record<string, unknown>)
            .map(([a, b]) => `${a} ${human(b)}`)
            .join(", ")
        : k === "judge" || k === "request_date"
          ? String(v)
          : human(v);
    parts.push(`${label}: ${value}`);
  }
  return parts.join(" · ");
}

/** Audit events, newest first. Shared by /audit and the request review screen. */
export default function AuditTable({ events, showRequest = true }: { events: AuditEvent[]; showRequest?: boolean }) {
  if (events.length === 0) return <p className="text-muted-foreground text-sm">No audit events yet.</p>;
  return (
    <ol className="divide-border divide-y">
      {events.map((e) => {
        const a = ACTIONS[e.action] ?? { text: e.action, tone: "neutral" as const };
        const summary = summarize(e.details);
        return (
          <li key={e.id} className="grid gap-2 py-3 text-sm sm:grid-cols-[11rem_1fr]">
            <div className="text-muted-foreground text-xs">
              <div className="whitespace-nowrap">{fmtDateTime(e.ts)}</div>
              <div className="font-mono">event #{e.id}</div>
            </div>
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={a.tone}>{a.text}</Badge>
                <span className="font-medium">{e.actor}</span>
                {showRequest && e.request_id != null && (
                  <Link href={`/requests/${e.request_id}`} className="text-primary underline-offset-4 hover:underline">
                    Request #{e.request_id}
                  </Link>
                )}
              </div>
              {summary && <p className="text-muted-foreground break-words">{summary}</p>}
              <details className="text-xs">
                <summary className="text-muted-foreground hover:text-foreground cursor-pointer">
                  Raw event and hash
                </summary>
                <pre className="bg-surface-muted mt-2 overflow-x-auto rounded-md p-3 font-mono text-[11px] leading-relaxed">
                  {JSON.stringify({ details: e.details, hash: e.hash, prev_hash: e.prev_hash }, null, 2)}
                </pre>
              </details>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
