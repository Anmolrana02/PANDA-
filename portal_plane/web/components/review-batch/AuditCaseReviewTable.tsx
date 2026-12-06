"use client";
// The selected provider's findings in the API's order (spec P2 C, W4), with a
// heading row whenever the group changes: provider details, then each
// location. The screen never sorts or regroups by itself.

import { Fragment } from "react";

import { Badge } from "@/components/ui/Badge";
import { ConfidenceBar } from "@/components/ui/ConfidenceBar";
import type { ReviewFinding } from "@/lib/api";
import {
  fieldLabel,
  outcomeLabel,
  outcomeTone,
  reviewStateLabel,
  reviewStateTone,
  stagedKindLabel,
  stagedKindTone,
} from "@/lib/labels";

/** "Provider details", or "Location N - <address>" (the location key when the address is missing). */
export function groupLabel(finding: ReviewFinding): string {
  if (finding.scope === "provider") return "Provider details";
  const where = finding.location?.display_address || finding.location_key;
  return `Location ${finding.location_number ?? "?"} - ${where}`;
}

export function AuditCaseReviewTable({
  findings,
  selectedKey,
  onSelect,
}: {
  findings: ReviewFinding[];
  selectedKey: string | null;
  onSelect: (findingKey: string) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table aria-label="Findings" className="w-full text-left text-sm">
        <thead className="text-xs text-muted">
          <tr>
            <th className="px-3 py-2 font-medium">Field</th>
            <th className="px-3 py-2 font-medium">Outcome</th>
            <th className="px-3 py-2 font-medium">Review state</th>
            <th className="px-3 py-2 font-medium">Confidence</th>
          </tr>
        </thead>
        <tbody>
          {findings.map((finding, index) => {
            const group = groupLabel(finding);
            const newGroup =
              index === 0 || groupLabel(findings[index - 1]) !== group;
            const selected = finding.finding_key === selectedKey;
            return (
              <Fragment key={finding.finding_key}>
                {newGroup && (
                  <tr className="bg-mist">
                    <th
                      colSpan={4}
                      scope="colgroup"
                      className="px-3 py-2 text-xs font-semibold"
                    >
                      {group}
                    </th>
                  </tr>
                )}
                <tr
                  aria-selected={selected}
                  onClick={() => onSelect(finding.finding_key)}
                  className={`h-11 cursor-pointer border-t border-line ${
                    selected ? "bg-teal-row" : "hover:bg-mist"
                  }`}
                >
                  <td
                    className={`border-l-[3px] px-3 py-2 ${
                      selected ? "border-l-teal" : "border-l-transparent"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={(event) => {
                        event.stopPropagation();
                        onSelect(finding.finding_key);
                      }}
                      className="text-left font-medium text-ink hover:underline"
                    >
                      {fieldLabel(finding.field)}
                    </button>
                  </td>
                  <td className="px-3 py-2">
                    <span className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={outcomeTone(finding.outcome)}>
                        {outcomeLabel(finding.outcome)}
                      </Badge>
                      {finding.needs_decision && finding.staged_kind && (
                        <Badge tone={stagedKindTone()}>
                          {stagedKindLabel(finding.staged_kind)}
                        </Badge>
                      )}
                    </span>
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone={reviewStateTone(finding.review_state)}>
                      {reviewStateLabel(finding.review_state)}
                    </Badge>
                  </td>
                  <td className="px-3 py-2">
                    <ConfidenceBar score={finding.confidence.score} />
                  </td>
                </tr>
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
