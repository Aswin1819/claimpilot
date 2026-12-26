// Status badges. Every badge pairs colour with an icon and words, so meaning never depends on colour alone.
import {
  AlertTriangle,
  CalendarClock,
  Check,
  CircleDashed,
  CircleHelp,
  Clock,
  PauseCircle,
  X,
  Zap,
} from "lucide-react";
import type { ReactNode } from "react";
import { Badge, type BadgeProps } from "@/components/ui/badge";
import type { CriterionStatus, Priority, PriorAuthRequest, Recommendation, RequestStatus } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";

type Tone = NonNullable<BadgeProps["tone"]>;
type Spec = { tone: Tone; icon: ReactNode; text: string };

const icon = (Icon: typeof Check) => <Icon aria-hidden="true" />;

export const REC: Record<Recommendation, Spec> = {
  likely_approve: { tone: "success", icon: icon(Check), text: "Likely approve" },
  needs_more_info: { tone: "warning", icon: icon(CircleHelp), text: "Needs more info" },
  likely_deny: { tone: "danger", icon: icon(X), text: "Likely deny" },
};

export function RecBadge({ rec, large }: { rec: Recommendation | null | undefined; large?: boolean }) {
  if (!rec) return <Badge tone="neutral">{icon(CircleDashed)}No AI recommendation</Badge>;
  const r = REC[rec];
  return (
    <Badge tone={r.tone} size={large ? "lg" : "sm"}>
      {r.icon}
      <span>
        <span className="sr-only">AI recommendation: </span>
        {r.text}
      </span>
    </Badge>
  );
}

const CRIT: Record<CriterionStatus, Spec> = {
  met: { tone: "success", icon: icon(Check), text: "Met" },
  not_met: { tone: "danger", icon: icon(X), text: "Not met" },
  insufficient: { tone: "warning", icon: icon(CircleHelp), text: "Not enough evidence" },
};

export function CriterionBadge({ status }: { status: CriterionStatus }) {
  const c = CRIT[status] ?? { tone: "neutral", icon: icon(CircleDashed), text: status };
  return (
    <Badge tone={c.tone}>
      {c.icon}
      {c.text}
    </Badge>
  );
}

const REQ: Record<string, Spec> = {
  pending_review: { tone: "info", icon: icon(Clock), text: "Awaiting review" },
  pended: { tone: "warning", icon: icon(PauseCircle), text: "Pended" },
  decided: { tone: "neutral", icon: icon(Check), text: "Decided" },
  review_failed: { tone: "danger", icon: icon(AlertTriangle), text: "AI review failed" },
};

export function RequestStatusBadge({ status }: { status: RequestStatus }) {
  const s = REQ[status] ?? { tone: "neutral", icon: icon(CircleDashed), text: status };
  return (
    <Badge tone={s.tone}>
      {s.icon}
      {s.text}
    </Badge>
  );
}

const DEC: Record<string, Spec> = {
  approve: { tone: "success", icon: icon(Check), text: "Approved" },
  deny: { tone: "danger", icon: icon(X), text: "Denied" },
  pend: { tone: "warning", icon: icon(PauseCircle), text: "Pended" },
};

export function DecisionBadge({ decision }: { decision: string }) {
  const d = DEC[decision] ?? { tone: "neutral", icon: icon(CircleDashed), text: decision };
  return (
    <Badge tone={d.tone}>
      {d.icon}
      {d.text}
    </Badge>
  );
}

/** Expedited requests must be decided within 72 hours (standard: 7 days), so they stand out. */
export function PriorityBadge({ priority }: { priority: Priority }) {
  if (priority !== "expedited") return null;
  return (
    <Badge tone="danger">
      {icon(Zap)}
      Expedited
    </Badge>
  );
}

/** The decision deadline of an open request; red once it has passed. */
export function DueBadge({ req }: { req: Pick<PriorAuthRequest, "due_at" | "overdue" | "status"> }) {
  if (!req.due_at || req.status === "decided") return null;
  return (
    <Badge tone={req.overdue ? "danger" : "neutral"}>
      {icon(req.overdue ? AlertTriangle : CalendarClock)}
      {req.overdue ? "Overdue since " : "Decide by "}
      {fmtDateTime(req.due_at)}
    </Badge>
  );
}
