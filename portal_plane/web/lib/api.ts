// The typed client for the portal API (spec P2 A4), one function per route in
// spec P1, with spec 09's corrections (P1-8 staged kinds, P1-10 staged_count).
// It calls the relative /api/v1 path, which the Next.js server forwards to
// FastAPI (app/api/v1/[...path]/route.ts); the browser never calls FastAPI.
//
// Shapes of Parts B-E follow P1's text; each is checked again when that API
// part is built (spec 09 build order).

// --- values ---

export type BatchState =
  | "OPEN"
  | "ASSIGNED"
  | "IN_PROGRESS"
  | "REVIEWER_DECIDED"
  | "EXPERT_REVIEW"
  | "CLOSED";
export type SendState = "NOT_SENT" | "SENDING" | "SENT" | "SEND_FAILED";
export type ValidationStatus =
  "CONFIRMED" | "DISCREPANCY" | "CANNOT_BE_VERIFIED" | "FATAL_FLAW";
export type Decision = "ACCEPT" | "MODIFY" | "OUTREACH" | "ESCALATE";
export type Stage = "REVIEW" | "EXPERT";
export type ReviewState =
  | "NEEDS_REVIEW"
  | "COMPLETED"
  | "FLAGGED_FOR_OUTREACH"
  | "ESCALATED"
  | "NO_ACTION_NEEDED";
export type RuleOrigin = "CLIENT_RULE" | "TEAM_RULE" | "PENDING_MENTOR";
export type Route =
  | "auto_confirm"
  | "needs_review"
  | "provider_outreach"
  | "escalate"
  | "fatal"
  | "expert";
export type StagedKind = "REVIEW" | "VERIFY" | "OUTREACH" | "ESCALATE";
export type CaseState = "ready" | "pending" | "failed" | "not_in_directory";
export type PendingStep =
  | "start_being_tried"
  | "waiting_for_worker"
  | "worker_on_it"
  | "results_arriving";

// --- answers ---

export interface Health {
  status: string;
}

/** P1 B1: one Gold provider in a search. */
export interface ProviderSummary {
  npi: string;
  name: string;
  npi_type: string | null;
  location_count: number;
}

/** P1 B2: a case as created. */
export interface AuditCaseSummary {
  case_id: string;
  npi: string;
  position: number;
  send_state: SendState;
  send_error: string | null;
}

/** P1 B2: a batch inside an audit answer. */
export interface AuditBatchSummary {
  batch_id: string;
  position: number;
  state: BatchState;
  assignee: string | null;
  case_count: number;
  cases?: AuditCaseSummary[];
}

/** P1 B2: one audit with its batches. */
export interface Audit {
  audit_id: string;
  name: string;
  gold_version: string;
  representation: string;
  created_by: string;
  created_at: string;
  batches: AuditBatchSummary[];
}

/** P1 B2: one line of the audit list. */
export interface AuditListItem {
  audit_id: string;
  name: string;
  created_at: string;
  batch_count: number;
  case_count: number;
  batch_states: BatchState[];
}

export interface NewAudit {
  name: string;
  npis: string[];
}

export interface Progress {
  done: number;
  total: number;
}

/** P1 C6: a provider in the batch view. */
export interface BatchCase {
  case_id: string;
  npi: string;
  name: string | null;
  npi_type: string | null;
  fully_actioned: boolean;
  send_state: SendState;
}

/** P1 C6: the batch view. */
export interface Batch {
  batch_id: string;
  audit_id: string;
  audit_name: string;
  position: number;
  state: BatchState;
  assignee: string | null;
  cases: BatchCase[];
  progress: Progress;
}

export interface LocationContext {
  display_address: string;
  location_name: string | null;
  practice_location_id: string | null;
}

export interface Confidence {
  scored: boolean;
  score: number | null;
  action: string;
}

/** A source of the finding (the report entry's SourceSummary). */
export interface SourceSummary {
  source_id: string;
  value: string | null;
  url: string;
  data_group: string;
  quality_label: string;
  source_last_update: string | null;
  retrieved_at: string;
  matches_directory: boolean | null;
  status_detail: string | null;
}

export interface LatestAction {
  decision: Decision;
  decided_value: string | null;
  feedback: string | null;
  reviewer: string;
  created_at: string;
}

/** P1 C3: one finding on the review screen. */
export interface ReviewFinding {
  finding_key: string;
  field: string;
  representation: string;
  location_key: string;
  scope: "provider" | "location";
  location: LocationContext | null;
  location_number: number | null;
  outcome: ValidationStatus;
  reason_code: string;
  gold_value: string | null;
  evidence_value: string | null;
  recommended_value: string | null;
  confidence: Confidence;
  sources: SourceSummary[];
  rationale: string;
  rule_origin: RuleOrigin;
  needs_decision: boolean;
  staged_kind: StagedKind | null;
  latest_action: LatestAction | null;
  review_state: ReviewState;
  allowed_decisions: Decision[];
  editable: boolean;
}

/** P1 C1 + spec 09 P1-10: a case's fields. */
export interface CaseFields {
  case_id: string;
  npi: string;
  state: CaseState;
  pending_step: PendingStep | null;
  failure_reason: string | null;
  route: Route | null;
  case_score: number | null;
  coverage: number | null;
  staged_count: number;
  findings: ReviewFinding[];
}

export interface NewAction {
  finding_key: string;
  decision: Decision;
  decided_value: string | null;
  feedback: string | null;
}

/** P1 D2 step 9: the updated finding and the batch progress. */
export interface SavedAction {
  finding: ReviewFinding;
  progress: Progress;
}

/** P1 D4: one saved decision. */
export interface HistoryItem {
  action_id: string;
  stage: Stage;
  decision: Decision;
  decided_value: string | null;
  feedback: string | null;
  reviewer: string;
  created_at: string;
}

/** P1 E1: one case that blocks a finish (in a BATCH_INCOMPLETE body). */
export interface MissingCase {
  case_id: string;
  report_missing: boolean;
  keys: string[];
}

/** P1 E4: the batch after a finish. */
export interface FinishedBatch {
  batch: Batch;
  /** Empty unless the batch went to EXPERT_REVIEW. */
  expert_review_keys: { case_id: string; finding_key: string }[];
}

// --- errors ---

/** An error answer: the API's status, code, message and whole body. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly body: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    body: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

const UNAVAILABLE_MESSAGE = "The service is not reachable, try again";

/** The words to show for a failed call: a 503 always reads as "not reachable" (P2 C6). */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.status === 503 ? UNAVAILABLE_MESSAGE : error.message;
  }
  return UNAVAILABLE_MESSAGE;
}

function unavailable(): ApiError {
  return new ApiError(503, "API_UNAVAILABLE", UNAVAILABLE_MESSAGE, {
    code: "API_UNAVAILABLE",
    message: UNAVAILABLE_MESSAGE,
  });
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

// --- client ---

export interface ApiOptions {
  /** Where the API is; default the forwarding route "/api/v1". */
  base?: string;
  fetch?: typeof globalThis.fetch;
}

type Query = Record<string, string | number | undefined>;

function withQuery(path: string, query?: Query): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query)) {
    if (value !== undefined) params.set(name, String(value));
  }
  const text = params.toString();
  return text ? `${path}?${text}` : path;
}

const piece = encodeURIComponent;

/** Build a client. Tests pass their own `fetch`. */
export function createApi(options: ApiOptions = {}) {
  const base = options.base ?? "/api/v1";
  const doFetch = options.fetch ?? ((...args) => globalThis.fetch(...args));

  async function call<T>(
    method: "GET" | "POST",
    path: string,
    body?: unknown,
  ): Promise<T> {
    const init: RequestInit = {
      method,
      headers: { accept: "application/json" },
    };
    if (body !== undefined) {
      init.headers = {
        accept: "application/json",
        "content-type": "application/json",
      };
      init.body = JSON.stringify(body);
    }
    let response: Response;
    try {
      response = await doFetch(`${base}${path}`, init);
    } catch {
      throw unavailable();
    }
    let data: unknown;
    try {
      data = await response.json();
    } catch {
      throw unavailable();
    }
    if (!response.ok) {
      if (!isRecord(data)) throw unavailable();
      const code = typeof data.code === "string" ? data.code : "UNKNOWN";
      const message =
        typeof data.message === "string" ? data.message : "request failed";
      throw new ApiError(response.status, code, message, data);
    }
    return data as T;
  }

  return {
    health: () => call<Health>("GET", "/health"),

    // Part B
    searchProviders: (q: string, limit?: number) =>
      call<ProviderSummary[]>("GET", withQuery("/providers", { q, limit })),
    listAudits: () => call<AuditListItem[]>("GET", "/audits"),
    getAudit: (auditId: string) =>
      call<Audit>("GET", `/audits/${piece(auditId)}`),
    createAudit: (audit: NewAudit) => call<Audit>("POST", "/audits", audit),

    // Part C
    getBatch: (batchId: string) =>
      call<Batch>("GET", `/batches/${piece(batchId)}`),
    getCaseFields: (caseId: string) =>
      call<CaseFields>("GET", `/cases/${piece(caseId)}/fields`),

    // Part D
    takeBatch: (batchId: string) =>
      call<Batch>("POST", `/batches/${piece(batchId)}/take`),
    saveAction: (caseId: string, action: NewAction) =>
      call<SavedAction>("POST", `/cases/${piece(caseId)}/actions`, action),
    getHistory: (caseId: string, findingKey: string) =>
      call<HistoryItem[]>(
        "GET",
        withQuery(`/cases/${piece(caseId)}/history`, {
          finding_key: findingKey,
        }),
      ),
    retryCase: (caseId: string) =>
      call<CaseFields>("POST", `/cases/${piece(caseId)}/retry`),

    // Part E
    finishBatch: (batchId: string) =>
      call<FinishedBatch>("POST", `/batches/${piece(batchId)}/finish`),
  };
}

export type PandaApi = ReturnType<typeof createApi>;

/** The client the screens use. */
export const api: PandaApi = createApi();
