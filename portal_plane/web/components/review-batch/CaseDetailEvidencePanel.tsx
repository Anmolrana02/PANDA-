"use client";
// The selected finding: its values, sources and rationale, the decision form
// and the history (spec P2 C). The parent keys this panel by case and finding,
// so unsaved text never survives a switch (C4). The form enables only what the
// API allows (W5); the API checks again anyway.

import { useEffect, useState } from "react";

import { groupLabel } from "@/components/review-batch/AuditCaseReviewTable";
import { Badge } from "@/components/ui/Badge";
import { Button, type ButtonVariant } from "@/components/ui/Button";
import { Notice } from "@/components/ui/Notice";
import { SectionLabel } from "@/components/ui/SectionLabel";
import {
  errorMessage,
  type Decision,
  type HistoryItem,
  type NewAction,
  type PandaApi,
  type ReviewFinding,
} from "@/lib/api";
import {
  confidenceLabel,
  dateTimeLabel,
  decisionLabel,
  DECISION_LABELS,
  fieldLabel,
  outcomeLabel,
  reviewStateLabel,
  ruleOriginLabel,
  stagedKindLabel,
} from "@/lib/labels";

/** What a save came to: saved, or not (with the words to show near the form, if any). */
export type SaveResult =
  { kind: "saved" } | { kind: "failed"; message: string | null };

const DECISIONS = Object.keys(DECISION_LABELS) as Decision[];
const FEEDBACK_LIMIT = 2000;
const INPUT =
  "mt-1 block w-full rounded-[10px] border border-line-strong bg-white px-3 py-2 text-sm focus-visible:border-teal";

/** Accept is the main action, Escalate is the expert one, the rest are plain. */
const DECISION_VARIANTS: Record<Decision, ButtonVariant> = {
  ACCEPT: "primary",
  MODIFY: "secondary",
  OUTREACH: "secondary",
  ESCALATE: "expert",
};

type History =
  | { kind: "loading" }
  | { kind: "ready"; items: HistoryItem[] }
  | { kind: "error"; message: string };

function matchLabel(matches: boolean | null): string {
  if (matches === null) return "-";
  return matches ? "Yes" : "No";
}

function Fact({ name, value }: { name: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted">{name}</dt>
      <dd className="break-words">{value}</dd>
    </div>
  );
}

export function CaseDetailEvidencePanel({
  api,
  caseId,
  finding,
  readOnly,
  expertReview = false,
  onSave,
  onPrevious,
  onNext,
}: {
  api: PandaApi;
  caseId: string;
  finding: ReviewFinding;
  readOnly: boolean;
  /** In Expert Review, Escalate is not offered at all (P2 D3). */
  expertReview?: boolean;
  onSave: (action: NewAction) => Promise<SaveResult>;
  onPrevious: (() => void) | null;
  onNext: (() => void) | null;
}) {
  const [decision, setDecision] = useState<Decision | null>(null);
  const [value, setValue] = useState("");
  const [feedback, setFeedback] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<History>({ kind: "loading" });
  const [historyRound, setHistoryRound] = useState(0);

  useEffect(() => {
    let current = true;
    api.getHistory(caseId, finding.finding_key).then(
      (items) => current && setHistory({ kind: "ready", items }),
      (failure: unknown) =>
        current &&
        setHistory({ kind: "error", message: errorMessage(failure) }),
    );
    return () => {
      current = false;
    };
  }, [api, caseId, finding.finding_key, historyRound]);

  const formOpen = finding.editable && !readOnly;
  const canSave =
    formOpen &&
    !saving &&
    decision !== null &&
    (decision !== "MODIFY" || value.trim() !== "");

  async function save() {
    if (!canSave || decision === null) return;
    setSaving(true);
    setError(null);
    const result = await onSave({
      finding_key: finding.finding_key,
      decision,
      decided_value: decision === "MODIFY" ? value : null,
      feedback: feedback.trim() === "" ? null : feedback,
    });
    setSaving(false);
    if (result.kind === "failed") {
      setError(result.message);
      return;
    }
    setDecision(null);
    setValue("");
    setFeedback("");
    setHistoryRound((round) => round + 1);
  }

  return (
    <section
      aria-label="Finding details"
      className="space-y-5 rounded-[14px] border border-line bg-white p-5 text-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="font-display text-lg font-semibold">
            {fieldLabel(finding.field)}
          </h3>
          <p className="text-xs text-muted">
            {finding.representation} · {groupLabel(finding)}
          </p>
        </div>
        <Badge tone="teal">{ruleOriginLabel(finding.rule_origin)}</Badge>
      </div>

      <div className="grid grid-cols-2 gap-3">
        <div className="rounded-[10px] bg-mist p-3">
          <SectionLabel>In directory</SectionLabel>
          <p className="mt-1 break-words">{finding.gold_value ?? "None"}</p>
        </div>
        {/* Spec 10 shows this tile only with a recommendation, but an existing
            test expects "None" when there is none (R1): a plain tile then. */}
        <div
          className={`rounded-[10px] p-3 ${
            finding.recommended_value !== null ? "bg-warn-bg" : "bg-mist"
          }`}
        >
          <SectionLabel>Recommended</SectionLabel>
          <p className="mt-1 break-words">
            {finding.recommended_value ?? "None"}
          </p>
        </div>
      </div>

      <dl className="grid grid-cols-2 gap-3">
        <Fact name="Outcome" value={outcomeLabel(finding.outcome)} />
        <Fact name="Reason code" value={finding.reason_code} />
        <Fact
          name="Confidence"
          value={confidenceLabel(finding.confidence.score)}
        />
        <Fact
          name="Review state"
          value={reviewStateLabel(finding.review_state)}
        />
        {finding.needs_decision && finding.staged_kind && (
          <Fact
            name="Staged action"
            value={stagedKindLabel(finding.staged_kind)}
          />
        )}
      </dl>

      <div className="space-y-2">
        <SectionLabel>Sources</SectionLabel>
        <div className="overflow-x-auto">
          <table aria-label="Sources" className="w-full text-left text-xs">
            <thead className="text-muted">
              <tr>
                <th className="py-1.5 pr-2 font-medium">Source</th>
                <th className="py-1.5 pr-2 font-medium">Value</th>
                <th className="py-1.5 pr-2 font-medium">Last updated</th>
                <th className="py-1.5 pr-2 font-medium">Retrieved</th>
                <th className="py-1.5 pr-2 font-medium">Link</th>
                <th className="py-1.5 font-medium">Matches directory</th>
              </tr>
            </thead>
            <tbody>
              {finding.sources.map((source, index) => (
                <tr
                  key={`${source.source_id}-${index}`}
                  className="border-t border-line"
                >
                  <td className="py-1.5 pr-2 font-semibold">
                    {source.source_id}
                  </td>
                  <td className="py-1.5 pr-2 break-words">
                    {source.value ?? "None"}
                  </td>
                  <td className="py-1.5 pr-2 text-muted">
                    {source.source_last_update ?? "-"}
                  </td>
                  <td className="py-1.5 pr-2 text-muted">
                    {dateTimeLabel(source.retrieved_at)}
                  </td>
                  <td className="py-1.5 pr-2">
                    {source.url ? (
                      <a
                        href={source.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-medium text-teal hover:underline"
                      >
                        Open
                      </a>
                    ) : (
                      "-"
                    )}
                  </td>
                  <td className="py-1.5">
                    {matchLabel(source.matches_directory)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="space-y-1">
        <h4 className="font-medium">Pipeline rationale</h4>
        <p className="leading-[1.55] whitespace-pre-wrap">
          {finding.rationale}
        </p>
      </div>

      <form
        aria-label="Decision"
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <div className="grid grid-cols-2 gap-2">
          {DECISIONS.filter(
            (option) => !(expertReview && option === "ESCALATE"),
          ).map((option) => (
            <Button
              key={option}
              variant={DECISION_VARIANTS[option]}
              aria-pressed={decision === option}
              disabled={
                !formOpen || !finding.allowed_decisions.includes(option)
              }
              onClick={() => setDecision(option)}
              className={
                decision === option ? "ring-2 ring-teal ring-offset-2" : ""
              }
            >
              {decisionLabel(option)}
            </Button>
          ))}
        </div>
        {decision === "MODIFY" && (
          <label className="block">
            <span className="text-xs font-medium text-muted">New value</span>
            <input
              value={value}
              onChange={(event) => setValue(event.target.value)}
              disabled={!formOpen}
              className={INPUT}
            />
          </label>
        )}
        <label className="block">
          <span className="text-xs font-medium text-muted">
            Feedback (optional)
          </span>
          <textarea
            value={feedback}
            maxLength={FEEDBACK_LIMIT}
            onChange={(event) => setFeedback(event.target.value)}
            disabled={!formOpen}
            rows={2}
            className={INPUT}
          />
        </label>
        {error !== null && <Notice tone="error">{error}</Notice>}
        <Button type="submit" disabled={!canSave} className="w-full">
          Save decision
        </Button>
      </form>

      <div className="space-y-2">
        <h4 className="font-medium">History</h4>
        {history.kind === "loading" && (
          <p className="text-muted">Loading history</p>
        )}
        {history.kind === "error" && (
          <Notice tone="error">{history.message}</Notice>
        )}
        {history.kind === "ready" && history.items.length === 0 && (
          <p className="text-muted">No decisions yet</p>
        )}
        {history.kind === "ready" && history.items.length > 0 && (
          <ol aria-label="History" className="space-y-3">
            {history.items.map((item) => (
              <li key={item.action_id} className="relative pl-5">
                <span
                  aria-hidden="true"
                  className="absolute top-1.5 left-0 size-2.5 rounded-full bg-teal"
                />
                <span className="font-medium">
                  {decisionLabel(item.decision)}
                </span>
                {item.decided_value !== null && <> → {item.decided_value}</>}
                <span className="text-muted">
                  {" "}
                  · {item.reviewer} · {dateTimeLabel(item.created_at)}
                  {item.stage === "EXPERT" && " · Expert review"}
                </span>
                {item.feedback !== null && <p>{item.feedback}</p>}
              </li>
            ))}
          </ol>
        )}
      </div>

      <div className="flex justify-between">
        <Button
          variant="secondary"
          disabled={onPrevious === null}
          onClick={() => onPrevious?.()}
        >
          Previous
        </Button>
        <Button
          variant="secondary"
          disabled={onNext === null}
          onClick={() => onNext?.()}
        >
          Next
        </Button>
      </div>
    </section>
  );
}
