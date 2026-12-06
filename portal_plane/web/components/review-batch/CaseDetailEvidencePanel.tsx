"use client";
// The selected finding: its values, sources and rationale, the decision form
// and the history (spec P2 C). The parent keys this panel by case and finding,
// so unsaved text never survives a switch (C4). The form enables only what the
// API allows (W5); the API checks again anyway.

import { useEffect, useState } from "react";

import { groupLabel } from "@/components/review-batch/AuditCaseReviewTable";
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
      <dt className="text-xs text-gray-600">{name}</dt>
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
      className="space-y-4 rounded border p-4 text-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-lg font-semibold">{fieldLabel(finding.field)}</h3>
          <p className="text-gray-600">
            {finding.representation} · {groupLabel(finding)}
          </p>
        </div>
        <span className="rounded bg-purple-100 px-2 py-0.5 text-xs text-purple-900">
          {ruleOriginLabel(finding.rule_origin)}
        </span>
      </div>

      <dl className="grid grid-cols-2 gap-3">
        <Fact
          name="Current directory value"
          value={finding.gold_value ?? "None"}
        />
        <Fact
          name="Recommended value"
          value={finding.recommended_value ?? "None"}
        />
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

      <table aria-label="Sources" className="w-full border text-left text-xs">
        <thead className="bg-gray-50">
          <tr>
            <th className="p-1.5">Source</th>
            <th className="p-1.5">Value</th>
            <th className="p-1.5">Last updated</th>
            <th className="p-1.5">Retrieved</th>
            <th className="p-1.5">Link</th>
            <th className="p-1.5">Matches directory</th>
          </tr>
        </thead>
        <tbody>
          {finding.sources.map((source, index) => (
            <tr key={`${source.source_id}-${index}`} className="border-t">
              <td className="p-1.5">{source.source_id}</td>
              <td className="p-1.5 break-words">{source.value ?? "None"}</td>
              <td className="p-1.5">{source.source_last_update ?? "-"}</td>
              <td className="p-1.5">{dateTimeLabel(source.retrieved_at)}</td>
              <td className="p-1.5">
                {source.url ? (
                  <a
                    href={source.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-blue-800 hover:underline"
                  >
                    Open
                  </a>
                ) : (
                  "-"
                )}
              </td>
              <td className="p-1.5">{matchLabel(source.matches_directory)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <div>
        <h4 className="font-medium">Pipeline rationale</h4>
        <p className="whitespace-pre-wrap text-gray-800">{finding.rationale}</p>
      </div>

      <form
        aria-label="Decision"
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <div className="flex flex-wrap gap-2">
          {DECISIONS.filter(
            (option) => !(expertReview && option === "ESCALATE"),
          ).map((option) => (
            <button
              key={option}
              type="button"
              aria-pressed={decision === option}
              disabled={
                !formOpen || !finding.allowed_decisions.includes(option)
              }
              onClick={() => setDecision(option)}
              className={`rounded border px-2 py-1 disabled:cursor-not-allowed disabled:opacity-40 ${
                decision === option
                  ? "border-blue-700 bg-blue-700 text-white"
                  : "bg-white hover:bg-gray-50"
              }`}
            >
              {decisionLabel(option)}
            </button>
          ))}
        </div>
        {decision === "MODIFY" && (
          <label className="block">
            <span className="text-xs text-gray-600">New value</span>
            <input
              value={value}
              onChange={(event) => setValue(event.target.value)}
              disabled={!formOpen}
              className="mt-1 block w-full rounded border px-2 py-1"
            />
          </label>
        )}
        <label className="block">
          <span className="text-xs text-gray-600">Feedback (optional)</span>
          <textarea
            value={feedback}
            maxLength={FEEDBACK_LIMIT}
            onChange={(event) => setFeedback(event.target.value)}
            disabled={!formOpen}
            rows={2}
            className="mt-1 block w-full rounded border px-2 py-1"
          />
        </label>
        {error !== null && (
          <p role="alert" className="text-red-700">
            {error}
          </p>
        )}
        <button
          type="submit"
          disabled={!canSave}
          className="rounded bg-blue-700 px-3 py-1.5 font-medium text-white hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Save decision
        </button>
      </form>

      <div>
        <h4 className="font-medium">History</h4>
        {history.kind === "loading" && (
          <p className="text-gray-600">Loading history</p>
        )}
        {history.kind === "error" && (
          <p className="text-red-700">{history.message}</p>
        )}
        {history.kind === "ready" && history.items.length === 0 && (
          <p className="text-gray-600">No decisions yet</p>
        )}
        {history.kind === "ready" && history.items.length > 0 && (
          <ol aria-label="History" className="space-y-1">
            {history.items.map((item) => (
              <li key={item.action_id} className="rounded bg-gray-50 p-2">
                <span className="font-medium">
                  {decisionLabel(item.decision)}
                </span>
                {item.decided_value !== null && <> → {item.decided_value}</>}
                <span className="text-gray-600">
                  {" "}
                  · {item.reviewer} · {dateTimeLabel(item.created_at)}
                  {item.stage === "EXPERT" && " · Expert review"}
                </span>
                {item.feedback !== null && (
                  <p className="text-gray-800">{item.feedback}</p>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>

      <div className="flex justify-between">
        <button
          type="button"
          disabled={onPrevious === null}
          onClick={() => onPrevious?.()}
          className="rounded border px-2 py-1 disabled:opacity-40"
        >
          Previous
        </button>
        <button
          type="button"
          disabled={onNext === null}
          onClick={() => onNext?.()}
          className="rounded border px-2 py-1 disabled:opacity-40"
        >
          Next
        </button>
      </div>
    </section>
  );
}
