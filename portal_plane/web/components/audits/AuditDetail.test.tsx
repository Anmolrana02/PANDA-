// @vitest-environment jsdom
// Spec P2 Part B3: one audit's batches.
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AuditDetail } from "@/components/audits/AuditDetail";
import { ApiError, type Audit } from "@/lib/api";
import { fakeApi } from "@/test-utils/fakeApi";

vi.mock("next/navigation", () => ({ useParams: () => ({ auditId: "aud-1" }) }));

const AUDIT: Audit = {
  audit_id: "aud-1",
  name: "Week 1",
  gold_version: "g",
  representation: "HPHC",
  created_by: "tester",
  created_at: "2026-12-05T10:00:00Z",
  batches: [
    {
      batch_id: "bat-1",
      position: 1,
      state: "ASSIGNED",
      assignee: "tester",
      case_count: 20,
    },
    {
      batch_id: "bat-2",
      position: 2,
      state: "OPEN",
      assignee: null,
      case_count: 5,
    },
  ],
};

describe("audit page", () => {
  it("B3 shows the batches in order with state, case count and an Open link", async () => {
    const getAudit = vi.fn(async () => AUDIT);
    render(<AuditDetail api={fakeApi({ getAudit })} />);
    expect(
      await screen.findByRole("heading", { name: "Week 1" }),
    ).toBeInTheDocument();
    expect(getAudit).toHaveBeenCalledWith("aud-1");
    const rows = within(
      screen.getByRole("table", { name: "Batches" }),
    ).getAllByRole("row");
    const [first, second] = rows.slice(1);
    expect(first).toHaveTextContent("Batch 1");
    expect(first).toHaveTextContent("Assigned");
    expect(first).toHaveTextContent("20");
    expect(
      within(first).getByRole("link", { name: "Open batch 1" }),
    ).toHaveAttribute("href", "/review/bat-1");
    expect(second).toHaveTextContent("Batch 2");
    expect(second).toHaveTextContent("Open");
  });

  it("an unknown audit shows the API's message", async () => {
    const getAudit = vi.fn(async () => {
      throw new ApiError(404, "NOT_FOUND", "audit not found");
    });
    render(<AuditDetail api={fakeApi({ getAudit })} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "audit not found",
    );
  });
});
