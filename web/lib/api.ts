// The whole ClaimPilot API contract in one place: TypeScript types for every response,
// plus one small function per endpoint. Pages import from here and never call fetch() directly.
//
// NEXT_PUBLIC_* variables are inlined into the browser bundle at build time, so changing
// the API URL for a production build means rebuilding (see the Dockerfile build arg).
import type { Role } from "./identity";
import { clearSession, getAccessToken } from "./oidc";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8103").replace(/\/$/, "");

// ---------------------------------------------------------------- types

/** The signed-in user, as the API read it from the access token. */
export interface Me {
  id: string;
  name: string;
  role: Role;
}

export interface PolicyReload {
  editions: Record<string, string[]>;
  chunks_added: number;
  chunks_removed: number;
}

export type Recommendation = "likely_approve" | "needs_more_info" | "likely_deny";
export type CriterionStatus = "met" | "not_met" | "insufficient";
export type Decision = "approve" | "deny" | "pend";
export type RequestStatus = "pending_review" | "pended" | "decided" | "review_failed" | (string & {});

export interface Health {
  status: string;
  judge: string;
  embedder: string;
  database: string;
}

export interface Criterion {
  id: string;
  title: string;
  question: string;
}

/** Which edition of a payer policy: the payer's version number plus a hash of the clause text. */
export interface PolicyVersion {
  version: string;
  effective_date: string;
  content_sha256: string;
}

export interface Service {
  service: string; // key, e.g. "cpap"
  label: string;
  code: string; // HCPCS / CPT code
  ncd: string; // CMS National Coverage Determination id, e.g. "240.4"
  criteria: Criterion[];
  policy_version: PolicyVersion; // the edition in force today
  editions?: PolicyVersion[]; // every edition on file, oldest first
}

export interface Patient {
  patient_id: string;
  name: string;
  birth_date: string;
  gender: string;
}

export interface PatientSummary extends Patient {
  active_conditions: string[];
  key_observations: { date: string; text: string }[];
}

export interface PolicyClause {
  clause_id: string;
  label: string; // e.g. "NCD 240.4 §B.5.a"
  section: string;
  text: string;
}

export interface Policy {
  id: string;
  title: string;
  url: string;
  clauses: PolicyClause[];
}

export interface Evidence {
  ref: string; // FHIR reference, e.g. "Observation/…"
  text: string;
  date: string | null;
}

export interface RetrievedClause {
  clause_id: string;
  label: string;
  bm25_rank: number | null; // null when the clause was not in that ranker's list
  dense_rank: number | null;
  rrf: number;
  rerank: number | null; // null when reranking is off
}

/** A fact line exactly as the model saw it: aliased ids, relative dates, identifiers redacted. */
export interface FactShown {
  alias: string;
  text: string;
  when: string;
}

export interface CriterionResult {
  criterion_id: string;
  title: string;
  question: string;
  required: boolean;
  status: CriterionStatus; // final status after citation validation
  model_status: CriterionStatus; // what the model said
  note: string; // non-empty when the status was downgraded
  rationale: string;
  evidence: Evidence[];
  clauses: PolicyClause[];
  invalid_citations: string[]; // aliases the model cited that it was never shown
  retrieved_clauses: RetrievedClause[];
  facts_shown: FactShown[];
  prompt_sha256: string;
  latency_ms: number;
}

export interface ReviewResult {
  patient_id: string;
  service: string;
  request_date: string;
  policy: { id: string; title: string; url: string } & Partial<PolicyVersion>;
  recommendation: Recommendation;
  criteria: CriterionResult[];
  judge: string;
  embedder: string;
  reranker: string;
  facts_considered: number;
  latency_ms: number;
  disclaimer: string;
}

export interface ReviewerDecision {
  id: number;
  reviewer: string;
  decision: Decision;
  overrides_ai: boolean;
  reason: string;
  created_at: string;
}

export type Priority = "standard" | "expedited";

export interface PolicyStatus {
  reviewed_with: Partial<PolicyVersion>;
  current: PolicyVersion; // the edition in force on the date of service
  service_date?: string;
  in_force_on_service_date?: boolean; // false: the date of service predates every edition on file
  newer_edition?: PolicyVersion | null; // takes effect after the date of service, so it does not apply
  changed: boolean; // the edition that applies differs from the one the AI review used
  checklist_written_for?: Partial<PolicyVersion>;
  checklist_outdated?: boolean; // the criterion checklist was written from another edition of the policy
}

export interface ReviewSummary {
  id: number;
  recommendation: Recommendation;
  judge: string;
  policy_version: string | null;
  policy_sha256: string | null;
  created_at: string;
}

export interface PreviousRequest {
  id: number;
  status: RequestStatus;
  decision: Decision | null;
  reason: string;
  reviewer: string | null;
  decided_at: string | null;
}

export interface PriorAuthRequest {
  id: number;
  patient_id: string;
  patient_name: string;
  service: string;
  service_label: string;
  request_date: string;
  service_date?: string;
  notes: string;
  status: RequestStatus;
  submitted_by: string;
  created_at: string;
  priority: Priority;
  expedite_reason: string;
  due_at: string | null; // decision deadline: 72 h expedited, 7 days standard
  overdue: boolean;
  resubmission_of: number | null;
  recommendation: Recommendation | null;
  policy_status: PolicyStatus | null;
  /** Set on the response to a submit or decision: patient identifiers were removed from free text. */
  identifiers_removed?: boolean;
  decisions: ReviewerDecision[];
  /** Present on the detail endpoint; omitted from the queue listing. */
  result?: ReviewResult | null;
  reviews?: ReviewSummary[];
  previous_request?: PreviousRequest | null;
}

export interface AuditEvent {
  id: number;
  ts: string;
  actor: string;
  action: string;
  request_id: number | null;
  details: Record<string, unknown> | null;
  hash: string;
  prev_hash: string;
}

export interface AuditVerify {
  valid: boolean;
  events_checked: number;
  broken_at_event_id: number | null;
  head_hash: string; // write it down outside the database; pass it back as pinned_head later
  problem?: string;
}

export interface NewRequest {
  patient_id: string;
  service: string;
  request_date?: string; // YYYY-MM-DD; server defaults to today
  service_date?: string; // planned date of service; picks the policy edition. Default: the request date
  notes?: string;
  priority?: Priority;
  expedite_reason?: string;
  resubmission_of?: number;
}

export interface NewDecision {
  decision: Decision;
  reason: string;
}

// ---------------------------------------------------------------- business rules mirrored from the API

/** Which AI recommendation each reviewer decision "agrees" with (DECISION_TO_REC in api.py). */
export const DECISION_TO_REC: Record<Decision, Recommendation> = {
  approve: "likely_approve",
  deny: "likely_deny",
  pend: "needs_more_info",
};

export const MIN_REASON_LENGTH = 10;

/** "request #12 for this patient … is still open" -> 12 (the API's 409 duplicate message). */
export function openDuplicateId(message: string): number | null {
  const m = /request #(\d+)/.exec(message);
  return m ? Number(m[1]) : null;
}

/** The API rejects (422) an override or a denial without a reason of 10+ characters. */
export function reasonRequired(decision: Decision, ai: Recommendation | null): "override" | "deny" | null {
  if (ai && DECISION_TO_REC[decision] !== ai) return "override";
  if (decision === "deny") return "deny";
  return null;
}

// ---------------------------------------------------------------- fetch helpers

/** Error carrying the HTTP status and FastAPI's `detail` message. */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Fired when the API says the sign-in is missing or expired; the session provider listens. */
export const SIGNED_OUT_EVENT = "claimpilot:signed-out";

// Every call carries the signed-in user's access token (lib/oidc.ts). The API reads who is acting
// from it, and from nothing else.
async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getAccessToken();
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(init?.headers || {}),
      },
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, `Cannot reach the ClaimPilot API at ${API_URL}. Is the backend running?`);
  }
  if (res.status === 401 && path !== "/api/me") {
    clearSession();
    window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      // FastAPI: HTTPException -> {detail: "text"}; validation errors -> {detail: [{msg, loc}, …]}
      if (typeof body.detail === "string") msg = body.detail;
      else if (Array.isArray(body.detail))
        msg = body.detail
          .map((d: { loc?: unknown[]; msg: string }) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`)
          .join("; ");
    } catch {
      /* non-JSON error body: keep the status line */
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------- endpoints

export const api = {
  health: () => call<Health>("/api/health"),
  me: () => call<Me>("/api/me"),
  /** Admin only: read the policy files again after a payer publishes an edition. */
  reloadPolicies: () => call<PolicyReload>("/api/policies/reload", { method: "POST" }),
  services: () => call<Service[]>("/api/services"),
  patients: () => call<Patient[]>("/api/patients"),
  patientSummary: (id: string) => call<PatientSummary>(`/api/patients/${encodeURIComponent(id)}/summary`),
  policy: (service: string) => call<Policy>(`/api/policies/${encodeURIComponent(service)}`),
  /** Runs the full AI review synchronously; takes a few seconds. */
  createRequest: (body: NewRequest) =>
    call<PriorAuthRequest>("/api/requests", { method: "POST", body: JSON.stringify(body) }),
  requests: () => call<PriorAuthRequest[]>("/api/requests"),
  /** Note: every GET of a request writes a `request.viewed` audit event (PHI access is audited). */
  request: (id: number | string) => call<PriorAuthRequest>(`/api/requests/${id}`),
  /** Runs the AI review again on the policy in force now (or after a failed review). */
  rereview: (id: number | string) => call<PriorAuthRequest>(`/api/requests/${id}/rereview`, { method: "POST" }),
  decide: (id: number | string, body: NewDecision) =>
    call<PriorAuthRequest>(`/api/requests/${id}/decision`, { method: "POST", body: JSON.stringify(body) }),
  audit: (requestId?: number | string, limit = 200) =>
    call<AuditEvent[]>(`/api/audit?limit=${limit}${requestId != null ? `&request_id=${requestId}` : ""}`),
  auditVerify: (pinnedHead?: string) =>
    call<AuditVerify>(`/api/audit/verify${pinnedHead ? `?pinned_head=${encodeURIComponent(pinnedHead)}` : ""}`),
};
