// @vitest-environment jsdom
// Spec P2 Part B1: the home page's audit list.
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AuditList } from "@/components/audits/AuditList";
import type { AuditListItem } from "@/lib/api";
import { fakeApi } from "@/test-utils/fakeApi";

const AUDITS: AuditListItem[] = [
  {
    audit_id: "aud-2",
    name: "Second",
    created_at: "2026-12-05T12:00:00Z",
    batch_count: 2,
    case_count: 25,
    batch_states: ["IN_PROGRESS", "OPEN"],
  },
  {
    audit_id: "aud-1",
    name: "First",
    created_at: "2026-12-04T12:00:00Z",
    batch_count: 1,
    case_count: 3,
    batch_states: ["CLOSED"],
  },
];

describe("audit list", () => {
  it("B5 lists audits in the API's order with their batch states", async () => {
    render(
      <AuditList api={fakeApi({ listAudits: vi.fn(async () => AUDITS) })} />,
    );
    const items = await screen.findAllByRole("listitem", { name: /audit/i });
    expect(
      items.map((item) => within(item).getByRole("link").textContent),
    ).toEqual(["Second", "First"]);
    expect(within(items[0]).getByText("In progress")).toBeInTheDocument();
    expect(within(items[0]).getByText("Open")).toBeInTheDocument();
    expect(within(items[0]).getByText("25 providers")).toBeInTheDocument();
    expect(within(items[1]).getByText("Closed")).toBeInTheDocument();
    expect(within(items[0]).getByRole("link")).toHaveAttribute(
      "href",
      "/audits/aud-2",
    );
  });

  it("no audits: an empty message and the New audit link", async () => {
    render(<AuditList api={fakeApi({ listAudits: vi.fn(async () => []) })} />);
    expect(await screen.findByText("No audits yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New audit" })).toHaveAttribute(
      "href",
      "/audits/new",
    );
  });
});
