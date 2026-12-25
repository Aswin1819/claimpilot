import { AlertTriangle, FileText, Landmark } from "lucide-react";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import type { CriterionResult } from "@/lib/api";
import { cn } from "@/lib/utils";
import { CriterionBadge } from "./Badges";

const EDGE: Record<string, string> = {
  met: "border-l-success",
  not_met: "border-l-danger",
  insufficient: "border-l-warning",
};

const rank = (v: number | null) => (v === null || v === undefined ? "—" : String(v));

/** One criterion: verdict, rationale, and the evidence and policy citations side by side. */
export default function CriterionCard({ c, index }: { c: CriterionResult; index: number }) {
  const headingId = `crit-${c.criterion_id}`;
  return (
    <article
      aria-labelledby={headingId}
      className={cn(
        "border-border bg-surface rounded-lg border border-l-4 shadow-sm",
        EDGE[c.status] ?? "border-l-border-strong",
      )}
    >
      <div className="flex flex-col gap-2 px-6 pt-4">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-muted-foreground text-xs font-semibold">Criterion {index + 1}</span>
          <CriterionBadge status={c.status} />
          {!c.required && <Badge>Optional</Badge>}
        </div>
        <h3 id={headingId} className="text-base font-semibold">
          {c.title}
        </h3>
        <p className="text-muted-foreground text-sm">{c.question}</p>
      </div>

      <div className="space-y-4 px-6 py-4">
        {c.note && (
          <Alert tone="warning" title="Verdict downgraded" role="note">
            {c.note} The model said <strong>{c.model_status.replace("_", " ")}</strong>.
          </Alert>
        )}
        {c.invalid_citations.length > 0 && (
          <Alert tone="warning" role="note" icon={<AlertTriangle aria-hidden="true" />}>
            The model cited ids it was never shown. They were discarded:{" "}
            <span className="font-mono">{c.invalid_citations.join(", ")}</span>
          </Alert>
        )}

        <div className="bg-surface-muted rounded-md px-4 py-3 text-sm leading-relaxed">
          <span className="font-semibold">Why: </span>
          {c.rationale || <span className="text-muted-foreground">No rationale given.</span>}
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          <section aria-label="Patient evidence cited" className="border-border rounded-md border p-4">
            <h4 className="text-muted-foreground mb-2 flex items-center gap-2 text-xs font-semibold tracking-wide uppercase">
              <FileText className="size-3.5" aria-hidden="true" /> Patient record cited
            </h4>
            {c.evidence.length ? (
              <ul className="space-y-2">
                {c.evidence.map((e) => (
                  <li key={e.ref} className="text-sm">
                    <p>{e.text}</p>
                    <p className="text-muted-foreground font-mono text-[11px]">
                      {e.date ?? "undated"} · {e.ref}
                    </p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-muted-foreground text-sm">No patient record cited.</p>
            )}
          </section>
          <section aria-label="Policy clauses cited" className="border-border rounded-md border p-4">
            <h4 className="text-muted-foreground mb-2 flex items-center gap-2 text-xs font-semibold tracking-wide uppercase">
              <Landmark className="size-3.5" aria-hidden="true" /> Policy clause cited
            </h4>
            {c.clauses.length ? (
              <ul className="space-y-2">
                {c.clauses.map((cl) => (
                  <li key={cl.clause_id} className="text-sm">
                    <p className="text-primary text-xs font-semibold">{cl.label}</p>
                    <p>{cl.text}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-muted-foreground text-sm">No policy clause cited.</p>
            )}
          </section>
        </div>

        {/* Native <details>: collapsible and keyboard-accessible with no JavaScript. */}
        <details className="group border-border rounded-md border">
          <summary className="text-muted-foreground hover:text-foreground cursor-pointer px-4 py-2 text-sm font-medium select-none">
            How the AI got here: search results and the exact (redacted) facts it saw
          </summary>
          <div className="border-border grid gap-4 border-t p-4 lg:grid-cols-2">
            <div className="min-w-0">
              <h5 className="text-muted-foreground mb-2 text-xs font-semibold">
                Policy clauses found by hybrid search
              </h5>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="text-muted-foreground text-left">
                    <tr>
                      <th scope="col" className="py-1 pr-2 font-medium">
                        Clause
                      </th>
                      <th scope="col" className="py-1 pr-2 font-medium">
                        Keyword rank
                      </th>
                      <th scope="col" className="py-1 pr-2 font-medium">
                        Vector rank
                      </th>
                      <th scope="col" className="py-1 pr-2 font-medium">
                        Fused
                      </th>
                      <th scope="col" className="py-1 font-medium">
                        Rerank
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-border divide-y font-mono">
                    {c.retrieved_clauses.map((r) => (
                      <tr key={r.clause_id}>
                        <td className="py-1 pr-2 font-sans">{r.label}</td>
                        <td className="py-1 pr-2">{rank(r.bm25_rank)}</td>
                        <td className="py-1 pr-2">{rank(r.dense_rank)}</td>
                        <td className="py-1 pr-2">{r.rrf}</td>
                        <td className="py-1">{rank(r.rerank)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="text-muted-foreground mt-2 text-[11px]">
                Ranks start at 0. Fused = reciprocal rank fusion score.
              </p>
            </div>
            <div className="min-w-0">
              <h5 className="text-muted-foreground mb-2 text-xs font-semibold">
                What the model saw (identifiers removed)
              </h5>
              <ul className="max-h-64 space-y-1 overflow-y-auto pr-1 text-xs">
                {c.facts_shown.map((f) => (
                  <li key={f.alias} className="grid grid-cols-[3rem_5.5rem_1fr] gap-2">
                    <span className="text-muted-foreground font-mono">{f.alias}</span>
                    <span className="text-muted-foreground whitespace-nowrap">{f.when}</span>
                    <span className="min-w-0 break-words">{f.text}</span>
                  </li>
                ))}
              </ul>
              <p className="text-muted-foreground mt-2 text-[11px]">
                Prompt SHA-256 <span className="font-mono">{c.prompt_sha256.slice(0, 16)}…</span> · {c.latency_ms} ms
              </p>
            </div>
          </div>
        </details>
      </div>
    </article>
  );
}
