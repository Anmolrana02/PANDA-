"use client";
// The selected provider's findings in the API's order (spec P2 C, W4), with a
// heading row whenever the group changes: provider details, then each
// location. The screen never sorts or regroups by itself.

import { Fragment } from "react";

import type { ReviewFinding } from "@/lib/api";
import {
  confidenceLabel,
  fieldLabel,
  outcomeLabel,
  reviewStateLabel,
  stagedKindLabel,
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
    <table aria-label="Findings" className="w-full border text-left text-sm">
      <thead className="bg-gray-50">
        <tr>
          <th className="p-2">Field</th>
          <th className="p-2">Outcome</th>
          <th className="p-2">Review state</th>
          <th className="p-2">Confidence</th>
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
                <tr className="border-t bg-gray-100">
                  <th colSpan={4} scope="colgroup" className="p-2 text-xs">
                    {group}
                  </th>
                </tr>
              )}
              <tr
                aria-selected={selected}
                onClick={() => onSelect(finding.finding_key)}
                className={`cursor-pointer border-t ${
                  selected ? "bg-blue-50" : "hover:bg-gray-50"
                }`}
              >
                <td className="p-2">
                  <button
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation();
                      onSelect(finding.finding_key);
                    }}
                    className="text-left font-medium text-blue-800 hover:underline"
                  >
                    {fieldLabel(finding.field)}
                  </button>
                </td>
                <td className="p-2">
                  {outcomeLabel(finding.outcome)}
                  {finding.needs_decision && finding.staged_kind && (
                    <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-900">
                      {stagedKindLabel(finding.staged_kind)}
                    </span>
                  )}
                </td>
                <td className="p-2">
                  {reviewStateLabel(finding.review_state)}
                </td>
                <td className="p-2">
                  {confidenceLabel(finding.confidence.score)}
                </td>
              </tr>
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}
