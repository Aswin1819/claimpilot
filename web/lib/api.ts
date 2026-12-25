// The whole ClaimPilot API contract in one place: TypeScript types for every response,
// plus one small function per endpoint. Pages import from here and never call fetch() directly.
//
// NEXT_PUBLIC_* variables are inlined into the browser bundle at build time, so changing
// the API URL for a production build means rebuilding (see the Dockerfile build arg).
export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8103").replace(/\/$/, "");

// ---------------------------------------------------------------- types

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

export interface Service {
  service: string; // key, e.g. "cpap"
  label: string;
  code: string; // HCPCS / CPT code
  ncd: string; // CMS National Coverage Determination id, e.g. "240.4"
  criteria: Criterion[];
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
  policy: { id: string; title: string; url: string };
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

export interface PriorAuthRequest {
  id: number;
  patient_id: string;
  patient_name: string;
  service: string;
  service_label: string;
  request_date: string;
  notes: string;
  status: RequestStatus;
  submitted_by: string;
  created_at: string;
  recommendation: Recommendation | null;
  /** Present on the detail endpoint; omitted from the queue listing. */
  result?: ReviewResult | null;
  decisions: ReviewerDecision[];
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
}

export interface NewRequest {
  patient_id: string;
  service: string;
  request_date?: string; // YYYY-MM-DD; server defaults to today
  notes?: string;
  submitted_by?: string;
}

export interface NewDecision {
  reviewer: string;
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

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, `Cannot reach the ClaimPilot API at ${API_URL}. Is the backend running?`);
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
  decide: (id: number | string, body: NewDecision) =>
    call<PriorAuthRequest>(`/api/requests/${id}/decision`, { method: "POST", body: JSON.stringify(body) }),
  audit: (requestId?: number | string, limit = 200) =>
    call<AuditEvent[]>(`/api/audit?limit=${limit}${requestId != null ? `&request_id=${requestId}` : ""}`),
  auditVerify: () => call<AuditVerify>("/api/audit/verify"),
};
