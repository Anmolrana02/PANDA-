// @vitest-environment jsdom
// Spec P2 Part C: the findings table (C1, staged kind badge 09 P2-3, C7 keyboard).
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AuditCaseReviewTable } from "@/components/review-batch/AuditCaseReviewTable";
import { finding, locationFinding } from "@/test-utils/reviewFixtures";

const FINDINGS = [
  finding(),
  finding({
    finding_key: "license_number|HPHC|PROVIDER",
    field: "license_number",
    outcome: "CONFIRMED",
    needs_decision: false,
    staged_kind: null,
    review_state: "NO_ACTION_NEEDED",
    confidence: { scored: false, score: null, action: "NONE" },
  }),
  locationFinding("practice_locations", 1),
  locationFinding("phone", 1, { staged_kind: "VERIFY" }),
  locationFinding("phone", 2, {
    location: null,
    location_key: "REPORTED-9",
    finding_key: "phone|HPHC|REPORTED-9",
  }),
];

function rowTexts(): string[] {
  const table = screen.getByRole("table", { name: "Findings" });
  return within(table)
    .getAllByRole("row")
    .slice(1)
    .map((row) => row.textContent ?? "");
}

describe("findings table", () => {
  it("C1 keeps the API order with a heading row per group", () => {
    render(
      <AuditCaseReviewTable
        findings={FINDINGS}
        selectedKey={null}
        onSelect={() => {}}
      />,
    );
    const rows = rowTexts();
    expect(rows[0]).toBe("Provider details");
    expect(rows[1]).toContain("Degree");
    expect(rows[2]).toContain("License number");
    expect(rows[3]).toBe("Location 1 - 10 Main St, Springfield");
    expect(rows[4]).toContain("Practice locations");
    expect(rows[5]).toContain("Phone");
    expect(rows[6]).toBe("Location 2 - REPORTED-9");
    expect(rows[7]).toContain("Phone");
    expect(rows).toHaveLength(8);
  });

  it("each row shows outcome, review state, confidence and the staged kind", () => {
    render(
      <AuditCaseReviewTable
        findings={FINDINGS}
        selectedKey={null}
        onSelect={() => {}}
      />,
    );
    const rows = rowTexts();
    expect(rows[1]).toContain("Change recommended");
    expect(rows[1]).toContain("Needs review");
    expect(rows[1]).toContain("84%");
    expect(rows[1]).toContain("Review change");
    expect(rows[2]).toContain("No change recommended");
    expect(rows[2]).toContain("No action needed");
    expect(rows[2]).toContain("Not scored");
    expect(rows[2]).not.toContain("Review change");
    expect(rows[5]).toContain("Verify value");
  });

  it("clicking a row or its button selects the finding; the selected row is marked", () => {
    const onSelect = vi.fn();
    render(
      <AuditCaseReviewTable
        findings={FINDINGS}
        selectedKey="degree|HPHC|PROVIDER"
        onSelect={onSelect}
      />,
    );
    const table = screen.getByRole("table", { name: "Findings" });
    const selected = within(table)
      .getAllByRole("row")
      .filter((row) => row.getAttribute("aria-selected") === "true");
    expect(selected).toHaveLength(1);
    expect(selected[0]).toHaveTextContent("Degree");

    fireEvent.click(screen.getByRole("button", { name: "License number" }));
    expect(onSelect).toHaveBeenLastCalledWith("license_number|HPHC|PROVIDER");
    fireEvent.click(screen.getByText("Not scored"));
    expect(onSelect).toHaveBeenCalledTimes(2);
  });

  it("spec 10 C6 the escalated review state uses the expert tone", () => {
    render(
      <AuditCaseReviewTable
        findings={[finding({ review_state: "ESCALATED" })]}
        selectedKey={null}
        onSelect={() => {}}
      />,
    );
    expect(screen.getByText("Escalated")).toHaveAttribute(
      "data-tone",
      "expert",
    );
  });
});
