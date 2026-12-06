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
  type NewAction,
  type PandaApi,
  type PendingStep,
} from "@/lib/api";
import {
  batchStateLabel,
  confidenceLabel,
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

  function pickProvider(next: string) {
    if (next === caseId) return;
    setCaseId(next);
    setFields({ kind: "loading" });
    setSelectedKey(null);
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
  const readOnly = current.state === "OPEN" || readOnlyMessage !== null;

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
        {barError !== null && (
          <p role="alert" className="text-red-700">
            {barError}
          </p>
        )}
      </section>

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
