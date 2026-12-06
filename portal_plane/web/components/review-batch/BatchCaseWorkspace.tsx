"use client";
// The review workspace for one batch (spec P2 Part C): the top bar, the
// providers in batch order, the selected provider's findings and the evidence
// panel. The page wraps this in <Suspense> because it reads the URL.
//
// Late answers (C3): every provider pick bumps `selection`. Each answer
// (fields, poll, retry, save) remembers the number it started with and is
// dropped when the reviewer has picked another provider since.

import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { AuditCaseReviewTable } from "@/components/review-batch/AuditCaseReviewTable";
import {
  CaseDetailEvidencePanel,
  type SaveResult,
} from "@/components/review-batch/CaseDetailEvidencePanel";
import {
  ApiError,
  api as realApi,
  errorMessage,
  type Batch,
  type CaseFields,
  type MissingCase,
  type NewAction,
  type PandaApi,
  type PendingStep,
} from "@/lib/api";
import {
  batchStateLabel,
  confidenceLabel,
  fieldLabel,
  percentLabel,
  routeLabel,
} from "@/lib/labels";

const POLL_MS = 5000;

/** 409 codes that mean the batch can no longer be changed from this page (C5). */
const READ_ONLY_CODES = new Set([
  "BATCH_NOT_TAKEN",
  "BATCH_READ_ONLY",
  "INVALID_STATE",
]);

/** Batch states the reviewer can finish from (P2 D1). */
const FINISHABLE = new Set(["ASSIGNED", "IN_PROGRESS", "EXPERT_REVIEW"]);
/** Batch states where nothing can be changed from the screen. */
const READ_ONLY_STATES = new Set(["OPEN", "REVIEWER_DECIDED", "CLOSED"]);

type CapturedKey = { case_id: string; finding_key: string };

/** The field label of a finding key (a JSON list whose first part is the field). */
function keyFieldLabel(findingKey: string): string {
  try {
    const parts: unknown = JSON.parse(findingKey);
    if (Array.isArray(parts) && typeof parts[0] === "string") {
      return fieldLabel(parts[0]);
    }
  } catch {
    // not a JSON key: show it as it is
  }
  return findingKey;
}

function missingFrom(error: unknown): MissingCase[] | null {
  if (!(error instanceof ApiError) || error.code !== "BATCH_INCOMPLETE") {
    return null;
  }
  const missing = error.body.missing;
  return Array.isArray(missing) ? (missing as MissingCase[]) : null;
}

function withoutDecision(count: number): string {
  return count === 1
    ? "1 finding without a decision"
    : `${count} findings without a decision`;
}

const PENDING_WORDS: Record<PendingStep, string> = {
  start_being_tried: "Starting the case",
  waiting_for_worker: "Waiting for a worker",
  worker_on_it: "The agent is working on it",
  results_arriving: "Results are arriving",
};

type Loaded<T> =
  | { kind: "loading" }
  | { kind: "ready"; value: T }
  | { kind: "error"; message: string };

function decisionsNeeded(count: number): string {
  return count === 1
    ? "1 finding needs a decision"
    : `${count} findings need a decision`;
}

function CaseSummary({ fields }: { fields: CaseFields }) {
  return (
    <section
      aria-label="Case summary"
      className="flex flex-wrap gap-x-6 gap-y-1 rounded border bg-gray-50 p-3 text-sm"
    >
      {fields.route !== null && (
        <span>
          Route: <strong>{routeLabel(fields.route)}</strong>
        </span>
      )}
      <span>
        Case score: <strong>{confidenceLabel(fields.case_score)}</strong>
      </span>
      {fields.coverage !== null && (
        <span>
          Coverage: <strong>{percentLabel(fields.coverage)}</strong>
        </span>
      )}
      <span>{decisionsNeeded(fields.staged_count)}</span>
    </section>
  );
}

export function BatchCaseWorkspace({
  api = realApi,
  pollMs = POLL_MS,
}: {
  api?: PandaApi;
  pollMs?: number;
}) {
  const { batchId } = useParams<{ batchId: string }>();
  const [batch, setBatch] = useState<Loaded<Batch>>({ kind: "loading" });
  const [caseId, setCaseId] = useState<string | null>(null);
  const [fields, setFields] = useState<Loaded<CaseFields>>({
    kind: "loading",
  });
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [readOnlyMessage, setReadOnlyMessage] = useState<string | null>(null);
  const [barError, setBarError] = useState<string | null>(null);
  const [retryError, setRetryError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [missing, setMissing] = useState<MissingCase[] | null>(null);
  const [expertKeys, setExpertKeys] = useState<CapturedKey[] | null>(null);
  const selection = useRef(0);
  // Bumped by every answer that sets the batch (take, save), so an older refresh never wins.
  const batchVersion = useRef(0);

  // The batch, once; the first provider is selected when it arrives.
  useEffect(() => {
    let current = true;
    api.getBatch(batchId).then(
      (value) => {
        if (!current) return;
        setBatch({ kind: "ready", value });
        setCaseId((picked) => picked ?? value.cases[0]?.case_id ?? null);
      },
      (error: unknown) =>
        current && setBatch({ kind: "error", message: errorMessage(error) }),
    );
    return () => {
      current = false;
    };
  }, [api, batchId]);

  // The selected provider's fields.
  useEffect(() => {
    if (caseId === null) return;
    const mine = ++selection.current;
    api.getCaseFields(caseId).then(
      (value) =>
        mine === selection.current && setFields({ kind: "ready", value }),
      (error: unknown) =>
        mine === selection.current &&
        setFields({ kind: "error", message: errorMessage(error) }),
    );
    return () => {
      selection.current += 1; // answers for this pick are now late
    };
  }, [api, caseId]);

  // C1: ask again while the case is pending; stops on any other state, pick or leaving.
  useEffect(() => {
    if (caseId === null || fields.kind !== "ready") return;
    if (fields.value.state !== "pending") return;
    const mine = selection.current;
    const timer = setTimeout(() => {
      api.getCaseFields(caseId).then(
        (value) =>
          mine === selection.current && setFields({ kind: "ready", value }),
        (error: unknown) =>
          mine === selection.current &&
          setFields({ kind: "error", message: errorMessage(error) }),
      );
    }, pollMs);
    return () => clearTimeout(timer);
  }, [api, caseId, fields, pollMs]);

  function pickProvider(next: string, findingKey: string | null = null) {
    if (next === caseId) {
      if (findingKey !== null) setSelectedKey(findingKey);
      return;
    }
    setCaseId(next);
    setFields({ kind: "loading" });
    setSelectedKey(findingKey);
    setRetryError(null);
    // refresh progress and done marks (a dropped late save may have moved them)
    const version = batchVersion.current;
    api.getBatch(batchId).then(
      (value) =>
        version === batchVersion.current && setBatch({ kind: "ready", value }),
      () => {}, // keep the batch already on screen
    );
  }

  function reloadFields() {
    if (caseId === null) return;
    const mine = selection.current;
    setFields({ kind: "loading" });
    api.getCaseFields(caseId).then(
      (value) =>
        mine === selection.current && setFields({ kind: "ready", value }),
      (error: unknown) =>
        mine === selection.current &&
        setFields({ kind: "error", message: errorMessage(error) }),
    );
  }

  async function take() {
    setBarError(null);
    try {
      const value = await api.takeBatch(batchId);
      batchVersion.current += 1;
      setBatch({ kind: "ready", value });
    } catch (error) {
      setBarError(errorMessage(error));
    }
  }

  async function finish() {
    setConfirming(false);
    setBarError(null);
    try {
      const answer = await api.finishBatch(batchId);
      batchVersion.current += 1;
      setBatch({ kind: "ready", value: answer.batch });
      setMissing(null);
      setExpertKeys(
        answer.batch.state === "EXPERT_REVIEW"
          ? answer.expert_review_keys
          : null,
      );
      reloadFields(); // D5: the selected case again, with its new editable flags
    } catch (error) {
      const list = missingFrom(error);
      if (list !== null) setMissing(list);
      else setBarError(errorMessage(error));
    }
  }

  async function retry() {
    if (caseId === null) return;
    const mine = selection.current;
    setRetryError(null);
    try {
      const value = await api.retryCase(caseId);
      if (mine === selection.current) setFields({ kind: "ready", value });
    } catch (error) {
      if (mine === selection.current) setRetryError(errorMessage(error));
    }
  }

  async function save(action: NewAction): Promise<SaveResult> {
    if (caseId === null) return { kind: "failed", message: null };
    const mine = selection.current;
    try {
      const saved = await api.saveAction(caseId, action);
      if (mine !== selection.current) return { kind: "failed", message: null };
      setFields((loaded) =>
        loaded.kind !== "ready"
          ? loaded
          : {
              kind: "ready",
              value: {
                ...loaded.value,
                findings: loaded.value.findings.map((finding) =>
                  finding.finding_key === saved.finding.finding_key
                    ? saved.finding
                    : finding,
                ),
              },
            },
      );
      batchVersion.current += 1;
      setBatch((loaded) =>
        loaded.kind !== "ready"
          ? loaded
          : {
              kind: "ready",
              value: { ...loaded.value, progress: saved.progress },
            },
      );
      return { kind: "saved" };
    } catch (error) {
      if (mine !== selection.current) return { kind: "failed", message: null };
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        READ_ONLY_CODES.has(error.code)
      ) {
        setReadOnlyMessage(error.message);
        return { kind: "failed", message: null };
      }
      return { kind: "failed", message: errorMessage(error) };
    }
  }

  if (batch.kind === "loading")
    return <p className="text-gray-600">Loading batch</p>;
  if (batch.kind === "error") {
    return (
      <p role="alert" className="text-red-700">
        {batch.message}
      </p>
    );
  }

  const current = batch.value;
  const readOnly =
    READ_ONLY_STATES.has(current.state) || readOnlyMessage !== null;
  const providerLabel = (id: string): string => {
    const item = current.cases.find((one) => one.case_id === id);
    return item ? (item.name ?? item.npi) : id;
  };

  return (
    <div className="space-y-4">
      <section
        aria-label="Batch"
        className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded border p-3"
      >
        <h2 className="text-lg font-semibold">{current.audit_name}</h2>
        <span>Batch {current.position}</span>
        <span>{batchStateLabel(current.state)}</span>
        <span>{current.assignee ?? "Not assigned"}</span>
        <span>
          {current.progress.done} of {current.progress.total} providers done
        </span>
        {current.state === "OPEN" && (
          <button
            type="button"
            onClick={() => void take()}
            className="rounded bg-blue-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-800"
          >
            Take batch
          </button>
        )}
        {FINISHABLE.has(current.state) && !confirming && (
          <button
            type="button"
            onClick={() => setConfirming(true)}
            className="rounded border border-blue-700 px-3 py-1.5 text-sm font-medium text-blue-800 hover:bg-blue-50"
          >
            Finish batch
          </button>
        )}
        {FINISHABLE.has(current.state) && confirming && (
          <span className="flex items-center gap-2 text-sm">
            <span>Finish this batch?</span>
            <button
              type="button"
              onClick={() => void finish()}
              className="rounded bg-blue-700 px-3 py-1.5 font-medium text-white hover:bg-blue-800"
            >
              Yes, finish
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className="rounded border px-3 py-1.5 hover:bg-gray-50"
            >
              Cancel
            </button>
          </span>
        )}
        {barError !== null && (
          <p role="alert" className="text-red-700">
            {barError}
          </p>
        )}
      </section>

      {missing !== null && (
        <section className="rounded bg-amber-50 p-3 text-sm text-amber-900">
          <p className="font-medium">Not finished. Still to do:</p>
          <ul aria-label="Still to do" className="mt-1 space-y-1">
            {missing.map((item) => (
              <li key={item.case_id}>
                <button
                  type="button"
                  onClick={() =>
                    pickProvider(item.case_id, item.keys[0] ?? null)
                  }
                  className="text-left underline hover:no-underline"
                >
                  {providerLabel(item.case_id)}:{" "}
                  {item.report_missing
                    ? "no report yet"
                    : withoutDecision(item.keys.length)}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {current.state === "EXPERT_REVIEW" && (
        <section
          aria-label="Expert review"
          className="rounded bg-purple-50 p-3 text-sm text-purple-900"
        >
          {expertKeys === null ? (
            <p className="font-medium">
              Expert review: settle the escalated findings
            </p>
          ) : (
            <>
              <p className="font-medium">
                Expert review: {expertKeys.length}{" "}
                {expertKeys.length === 1 ? "finding" : "findings"} to settle
              </p>
              <ul className="mt-1 space-y-1">
                {expertKeys.map((key) => (
                  <li key={`${key.case_id}|${key.finding_key}`}>
                    <button
                      type="button"
                      onClick={() => pickProvider(key.case_id, key.finding_key)}
                      className="text-left underline hover:no-underline"
                    >
                      {providerLabel(key.case_id)}:{" "}
                      {keyFieldLabel(key.finding_key)}
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      )}
      {current.state === "CLOSED" && (
        <p className="rounded bg-gray-100 p-2 font-medium text-gray-800">
          This batch is closed
        </p>
      )}

      {current.state === "OPEN" && (
        <p className="rounded bg-amber-50 p-2 text-amber-900">
          Take this batch to start reviewing
        </p>
      )}
      {readOnlyMessage !== null && (
        <p className="rounded bg-red-50 p-2 text-red-800">{readOnlyMessage}</p>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[14rem_1fr_26rem]">
        <nav aria-label="Providers">
          <ul className="divide-y rounded border text-sm">
            {current.cases.map((item) => (
              <li key={item.case_id}>
                <button
                  type="button"
                  aria-current={item.case_id === caseId ? "true" : undefined}
                  onClick={() => pickProvider(item.case_id)}
                  className={`block w-full p-2 text-left ${
                    item.case_id === caseId ? "bg-blue-50" : "hover:bg-gray-50"
                  }`}
                >
                  <span className="block font-medium">
                    {item.name ?? item.npi}
                  </span>
                  <span className="block text-xs text-gray-600">
                    {item.npi_type ?? ""}
                    {item.name !== null && ` · ${item.npi}`}
                  </span>
                  {item.fully_actioned && (
                    <span className="text-xs text-green-800">Done</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </nav>

        {caseId !== null && (
          <CaseArea
            api={api}
            caseId={caseId}
            fields={fields}
            selectedKey={selectedKey}
            onSelect={setSelectedKey}
            readOnly={readOnly}
            expertReview={current.state === "EXPERT_REVIEW"}
            onSave={save}
            onRetry={() => void retry()}
            onReload={reloadFields}
            retryError={retryError}
          />
        )}
      </div>
    </div>
  );
}

function CaseArea({
  api,
  caseId,
  fields,
  selectedKey,
  onSelect,
  readOnly,
  expertReview,
  onSave,
  onRetry,
  onReload,
  retryError,
}: {
  api: PandaApi;
  caseId: string;
  fields: Loaded<CaseFields>;
  selectedKey: string | null;
  onSelect: (key: string) => void;
  readOnly: boolean;
  expertReview: boolean;
  onSave: (action: NewAction) => Promise<SaveResult>;
  onRetry: () => void;
  onReload: () => void;
  retryError: string | null;
}) {
  if (fields.kind === "loading")
    return <p className="text-gray-600">Loading provider</p>;
  if (fields.kind === "error") {
    return (
      <div className="space-y-2">
        <p role="alert" className="text-red-700">
          {fields.message}
        </p>
        <button
          type="button"
          onClick={onReload}
          className="rounded border px-3 py-1.5 text-sm hover:bg-gray-50"
        >
          Try again
        </button>
      </div>
    );
  }
  const value = fields.value;
  if (value.state === "pending") {
    return (
      <p role="status" className="text-gray-700">
        {value.pending_step
          ? PENDING_WORDS[value.pending_step]
          : "Starting the case"}
      </p>
    );
  }
  if (value.state === "not_in_directory") {
    return (
      <p className="text-gray-700">This provider is not in the directory</p>
    );
  }
  if (value.state === "failed") {
    return (
      <div className="space-y-2">
        <p className="text-red-800">{value.failure_reason}</p>
        <button
          type="button"
          onClick={onRetry}
          className="rounded border px-3 py-1.5 text-sm hover:bg-gray-50"
        >
          Retry
        </button>
        {retryError !== null && (
          <p role="alert" className="text-red-700">
            {retryError}
          </p>
        )}
      </div>
    );
  }

  const findings = value.findings;
  const index = Math.max(
    0,
    findings.findIndex((finding) => finding.finding_key === selectedKey),
  );
  const selected = findings[index];
  return (
    <>
      <div className="space-y-3">
        <CaseSummary fields={value} />
        {findings.length === 0 ? (
          <p className="text-gray-600">This case has no findings</p>
        ) : (
          <AuditCaseReviewTable
            findings={findings}
            selectedKey={selected.finding_key}
            onSelect={onSelect}
          />
        )}
      </div>
      {selected !== undefined && (
        <CaseDetailEvidencePanel
          key={`${caseId}|${selected.finding_key}`}
          api={api}
          caseId={caseId}
          finding={selected}
          readOnly={readOnly}
          expertReview={expertReview}
          onSave={onSave}
          onPrevious={
            index > 0 ? () => onSelect(findings[index - 1].finding_key) : null
          }
          onNext={
            index < findings.length - 1
              ? () => onSelect(findings[index + 1].finding_key)
              : null
          }
        />
      )}
    </>
  );
}
