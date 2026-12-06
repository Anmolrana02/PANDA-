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
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Notice } from "@/components/ui/Notice";
import { ProgressBar } from "@/components/ui/ProgressBar";
import { SectionLabel } from "@/components/ui/SectionLabel";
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
  batchStateTone,
  confidenceLabel,
  fieldLabel,
  npiTail,
  percentLabel,
  routeLabel,
  routeTone,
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

function CaseSummary({
  fields,
  providerName,
}: {
  fields: CaseFields;
  providerName: string;
}) {
  return (
    <section
      aria-label="Case summary"
      className="flex flex-wrap items-center gap-x-4 gap-y-2"
    >
      <h3 className="font-display text-lg font-semibold">{providerName}</h3>
      {fields.route !== null && (
        <Badge tone={routeTone(fields.route)}>{routeLabel(fields.route)}</Badge>
      )}
      <span className="text-sm text-muted">
        Case score{" "}
        <strong className="text-ink">
          {confidenceLabel(fields.case_score)}
        </strong>
      </span>
      {fields.coverage !== null && (
        <span className="text-sm text-muted">
          Coverage{" "}
          <strong className="text-ink">{percentLabel(fields.coverage)}</strong>
        </span>
      )}
      <span className="text-sm font-medium">
        {decisionsNeeded(fields.staged_count)}
      </span>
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
    return <p className="text-muted">Loading batch</p>;
  if (batch.kind === "error") {
    return <Notice tone="error">{batch.message}</Notice>;
  }

  const current = batch.value;
  const readOnly =
    READ_ONLY_STATES.has(current.state) || readOnlyMessage !== null;
  const providerLabel = (id: string): string => {
    const item = current.cases.find((one) => one.case_id === id);
    return item ? (item.name ?? npiTail(item.npi)) : id;
  };
  const selectedCase = current.cases.find((one) => one.case_id === caseId);
  const selectedName = selectedCase
    ? (selectedCase.name ?? npiTail(selectedCase.npi))
    : "";
  const linkClass = "text-left font-medium underline hover:no-underline";

  return (
    <div className="space-y-4">
      <Card label="Batch" className="space-y-3">
        <p className="text-xs text-muted">
          {current.audit_name} · Batch {current.position}
        </p>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <h2 className="font-display text-2xl font-bold">Review batch</h2>
          <Badge tone={batchStateTone(current.state)}>
            {batchStateLabel(current.state)}
          </Badge>
          <span className="text-sm text-muted">
            {current.assignee ?? "Not assigned"}
          </span>
          <div className="min-w-48 flex-1 space-y-1">
            <p className="text-sm font-medium">
              {current.progress.done} of {current.progress.total} providers done
            </p>
            <ProgressBar
              value={current.progress.done}
              max={current.progress.total}
              label={`${current.progress.done} of ${current.progress.total} providers done`}
            />
          </div>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {current.state === "OPEN" && (
              <Button onClick={() => void take()}>Take batch</Button>
            )}
            {FINISHABLE.has(current.state) && !confirming && (
              <Button onClick={() => setConfirming(true)}>Finish batch</Button>
            )}
            {FINISHABLE.has(current.state) && confirming && (
              <span className="flex flex-wrap items-center gap-2 text-sm">
                <span>Finish this batch?</span>
                <Button onClick={() => void finish()}>Yes, finish</Button>
                <Button
                  variant="secondary"
                  onClick={() => setConfirming(false)}
                >
                  Cancel
                </Button>
              </span>
            )}
          </div>
        </div>
        {barError !== null && <Notice tone="error">{barError}</Notice>}
      </Card>

      {missing !== null && (
        <Notice tone="warn">
          <p className="font-medium">Not finished. Still to do:</p>
          <ul aria-label="Still to do" className="mt-1 space-y-1">
            {missing.map((item) => (
              <li key={item.case_id}>
                <button
                  type="button"
                  onClick={() =>
                    pickProvider(item.case_id, item.keys[0] ?? null)
                  }
                  className={`${linkClass} text-teal`}
                >
                  {providerLabel(item.case_id)}:{" "}
                  {item.report_missing
                    ? "no report yet"
                    : withoutDecision(item.keys.length)}
                </button>
              </li>
            ))}
          </ul>
        </Notice>
      )}

      {current.state === "EXPERT_REVIEW" && (
        <section aria-label="Expert review">
          <Notice tone="expert">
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
                        onClick={() =>
                          pickProvider(key.case_id, key.finding_key)
                        }
                        className={`${linkClass} text-teal`}
                      >
                        {providerLabel(key.case_id)}:{" "}
                        {keyFieldLabel(key.finding_key)}
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </Notice>
        </section>
      )}
      {current.state === "CLOSED" && (
        <Notice tone="ok">
          <p className="font-medium">This batch is closed</p>
        </Notice>
      )}

      {current.state === "OPEN" && (
        <Notice tone="info">Take this batch to start reviewing</Notice>
      )}
      {readOnlyMessage !== null && (
        <Notice tone="error">{readOnlyMessage}</Notice>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[260px_minmax(0,1fr)_26rem]">
        <Card className="p-0 lg:self-start">
          <div className="px-4 pt-4 pb-2">
            <SectionLabel>Providers</SectionLabel>
          </div>
          <nav aria-label="Providers">
            <ul className="pb-2 text-sm">
              {current.cases.map((item) => {
                const selected = item.case_id === caseId;
                const working =
                  selected &&
                  fields.kind === "ready" &&
                  fields.value.state === "pending";
                return (
                  <li key={item.case_id}>
                    <button
                      type="button"
                      aria-current={selected ? "true" : undefined}
                      onClick={() => pickProvider(item.case_id)}
                      className={`block min-h-11 w-full border-l-[3px] px-4 py-2 text-left ${
                        selected
                          ? "border-l-teal bg-teal-soft"
                          : "border-l-transparent hover:bg-mist"
                      }`}
                    >
                      <span className="flex items-start justify-between gap-2">
                        <span
                          className={`block ${selected ? "font-semibold" : "font-medium"}`}
                        >
                          {item.name ?? npiTail(item.npi)}
                        </span>
                        {item.fully_actioned && <Badge tone="ok">Done</Badge>}
                      </span>
                      <span className="block text-xs text-muted">
                        {item.npi_type ?? ""}
                        {item.name !== null &&
                          `${item.npi_type ? " · " : ""}NPI ${npiTail(item.npi)}`}
                      </span>
                      {working && (
                        <span className="block text-xs text-muted">
                          Working…
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>
        </Card>

        {caseId !== null && (
          <CaseArea
            api={api}
            caseId={caseId}
            providerName={selectedName}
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
  providerName,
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
  providerName: string;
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
  // Everything except a ready case sits in one card across the two right columns.
  const wide = "space-y-3 lg:col-span-2";
  if (fields.kind === "loading")
    return (
      <Card className={wide}>
        <p className="text-muted">Loading provider</p>
      </Card>
    );
  if (fields.kind === "error") {
    return (
      <Card className={wide}>
        <Notice tone="error">{fields.message}</Notice>
        <Button variant="secondary" onClick={onReload}>
          Try again
        </Button>
      </Card>
    );
  }
  const value = fields.value;
  if (value.state === "pending") {
    return (
      <Card className={wide}>
        <Notice tone="info">
          <span className="flex items-center gap-2">
            <span
              aria-hidden="true"
              className="pulse-dot size-2 rounded-full bg-teal"
            />
            {value.pending_step
              ? PENDING_WORDS[value.pending_step]
              : "Starting the case"}
          </span>
        </Notice>
      </Card>
    );
  }
  if (value.state === "not_in_directory") {
    return (
      <Card className={wide}>
        <Notice tone="warn">This provider is not in the directory</Notice>
      </Card>
    );
  }
  if (value.state === "failed") {
    return (
      <Card className={wide}>
        <Notice tone="error">{value.failure_reason}</Notice>
        <Button variant="secondary" onClick={onRetry}>
          Retry
        </Button>
        {retryError !== null && <Notice tone="error">{retryError}</Notice>}
      </Card>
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
      <Card className="min-w-0 space-y-4 lg:self-start">
        <CaseSummary fields={value} providerName={providerName} />
        {findings.length === 0 ? (
          <p className="text-muted">This case has no findings</p>
        ) : (
          <AuditCaseReviewTable
            findings={findings}
            selectedKey={selected.finding_key}
            onSelect={onSelect}
          />
        )}
      </Card>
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
