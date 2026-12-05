// The words shown to people, in one place (spec P2 A5, spec 09 P2-2).
// A value the screen doesn't know yet is shown as it is, never hidden.

import type {
  BatchState,
  Decision,
  ReviewState,
  Route,
  RuleOrigin,
  StagedKind,
  ValidationStatus,
} from "@/lib/api";

type Labels<K extends string> = Readonly<Record<K, string>>;

export const OUTCOME_LABELS: Labels<ValidationStatus> = {
  CONFIRMED: "No change recommended",
  DISCREPANCY: "Change recommended",
  CANNOT_BE_VERIFIED: "Cannot be verified",
  FATAL_FLAW: "Fatal flaw",
};

export const DECISION_LABELS: Labels<Decision> = {
  ACCEPT: "Accept recommendation",
  MODIFY: "Modify value",
  OUTREACH: "Flag for outreach",
  ESCALATE: "Escalate",
};

export const REVIEW_STATE_LABELS: Labels<ReviewState> = {
  NEEDS_REVIEW: "Needs review",
  COMPLETED: "Completed",
  FLAGGED_FOR_OUTREACH: "Flagged for outreach",
  ESCALATED: "Escalated",
  NO_ACTION_NEEDED: "No action needed",
};

export const RULE_ORIGIN_LABELS: Labels<RuleOrigin> = {
  CLIENT_RULE: "Rule from client",
  TEAM_RULE: "Rule from PANDA team",
  PENDING_MENTOR: "No rule yet",
};

export const ROUTE_LABELS: Labels<Route> = {
  auto_confirm: "Auto-confirmed",
  needs_review: "Needs review",
  provider_outreach: "Provider outreach",
  escalate: "Escalated: low confidence",
  fatal: "Fatal flaw",
  expert: "Expert review needed",
};

export const STAGED_KIND_LABELS: Labels<StagedKind> = {
  REVIEW: "Review change",
  VERIFY: "Verify value",
  OUTREACH: "Contact provider",
  ESCALATE: "Escalate",
};

export const BATCH_STATE_LABELS: Labels<BatchState> = {
  OPEN: "Open",
  ASSIGNED: "Assigned",
  IN_PROGRESS: "In progress",
  REVIEWER_DECIDED: "Reviewer decided",
  EXPERT_REVIEW: "Expert review",
  CLOSED: "Closed",
};

function lookup(
  labels: Readonly<Record<string, string>>,
  value: string,
): string {
  return Object.hasOwn(labels, value) ? labels[value] : value;
}

export const outcomeLabel = (value: string): string =>
  lookup(OUTCOME_LABELS, value);
export const decisionLabel = (value: string): string =>
  lookup(DECISION_LABELS, value);
export const reviewStateLabel = (value: string): string =>
  lookup(REVIEW_STATE_LABELS, value);
export const ruleOriginLabel = (value: string): string =>
  lookup(RULE_ORIGIN_LABELS, value);
export const routeLabel = (value: string): string =>
  lookup(ROUTE_LABELS, value);
export const stagedKindLabel = (value: string): string =>
  lookup(STAGED_KIND_LABELS, value);
export const batchStateLabel = (value: string): string =>
  lookup(BATCH_STATE_LABELS, value);

/** An ISO time in the reader's local date and time; text that isn't a time stays as it is. */
export function dateTimeLabel(iso: string): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return iso;
  return when.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

/** `accepting_new_patients` -> "Accepting new patients". */
export function fieldLabel(field: string): string {
  const words = field.replaceAll("_", " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** 0.85 -> "85%". Rounded to a whole percent, half up (0.835 -> "84%"). */
export function percentLabel(share: number): string {
  // toFixed first: 0.835 * 100 is 83.49999... in floating point.
  return `${Math.round(Number((share * 100).toFixed(6)))}%`;
}

/** A confidence score as a whole percent; null (unscored) -> "Not scored". */
export function confidenceLabel(score: number | null): string {
  return score === null ? "Not scored" : percentLabel(score);
}
