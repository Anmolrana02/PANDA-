// Made-up answers for the review workspace tests (spec P2 Part C). No real
// provider data: names, NPIs and addresses are invented.
import type {
  Batch,
  CaseFields,
  ReviewFinding,
  SourceSummary,
} from "@/lib/api";

export function source(overrides: Partial<SourceSummary> = {}): SourceSummary {
  return {
    source_id: "nppes",
    value: "MD",
    url: "https://example.test/nppes/0001",
    data_group: "registry",
    quality_label: "high",
    source_last_update: "2026-11-01",
    retrieved_at: "2026-12-05T10:00:00Z",
    matches_directory: false,
    status_detail: null,
    ...overrides,
  };
}

export function finding(overrides: Partial<ReviewFinding> = {}): ReviewFinding {
  return {
    finding_key: "degree|HPHC|PROVIDER",
    field: "degree",
    representation: "HPHC",
    location_key: "PROVIDER",
    scope: "provider",
    location: null,
    location_number: null,
    outcome: "DISCREPANCY",
    reason_code: "VALUE_MISMATCH",
    gold_value: "DO",
    evidence_value: "MD",
    recommended_value: "MD",
    confidence: { scored: true, score: 0.835, action: "REVIEW" },
    sources: [source()],
    rationale: "Two sources disagree with the directory.",
    rule_origin: "CLIENT_RULE",
    needs_decision: true,
    staged_kind: "REVIEW",
    latest_action: null,
    review_state: "NEEDS_REVIEW",
    allowed_decisions: ["ACCEPT", "MODIFY", "OUTREACH", "ESCALATE"],
    editable: true,
    ...overrides,
  };
}

export function locationFinding(
  field: string,
  number: number,
  overrides: Partial<ReviewFinding> = {},
): ReviewFinding {
  const key = `PL-000${number}`;
  return finding({
    finding_key: `${field}|HPHC|${key}`,
    field,
    location_key: key,
    scope: "location",
    location: {
      display_address: `${number}0 Main St, Springfield`,
      location_name: null,
      practice_location_id: key,
    },
    location_number: number,
    ...overrides,
  });
}

export function readyCase(overrides: Partial<CaseFields> = {}): CaseFields {
  return {
    case_id: "case-a",
    npi: "1000000001",
    state: "ready",
    pending_step: null,
    failure_reason: null,
    route: "needs_review",
    case_score: 0.7,
    coverage: 0.85,
    staged_count: 1,
    findings: [finding()],
    ...overrides,
  };
}

export function waitingCase(
  state: CaseFields["state"],
  overrides: Partial<CaseFields> = {},
): CaseFields {
  return readyCase({
    state,
    route: null,
    case_score: null,
    coverage: null,
    staged_count: 0,
    findings: [],
    ...overrides,
  });
}

export function batch(overrides: Partial<Batch> = {}): Batch {
  return {
    batch_id: "bat-1",
    audit_id: "aud-1",
    audit_name: "Week 1",
    position: 1,
    state: "ASSIGNED",
    assignee: "tester",
    cases: [
      {
        case_id: "case-a",
        npi: "1000000001",
        name: "Alex Doe",
        npi_type: "individual",
        fully_actioned: false,
        send_state: "SENT",
      },
      {
        case_id: "case-b",
        npi: "1000000002",
        name: "Blake Roe",
        npi_type: "individual",
        fully_actioned: false,
        send_state: "SENT",
      },
    ],
    progress: { done: 0, total: 2 },
    ...overrides,
  };
}

/** A promise the test resolves when it wants. */
export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}
