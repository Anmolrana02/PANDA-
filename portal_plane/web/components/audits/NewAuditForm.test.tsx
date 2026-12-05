// @vitest-environment jsdom
// Spec P2 Part B2: the new audit screen.
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { NewAuditForm } from "@/components/audits/NewAuditForm";
import { ApiError, type ProviderSummary } from "@/lib/api";
import { fakeApi } from "@/test-utils/fakeApi";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const PROVIDERS: ProviderSummary[] = [
  {
    npi: "1000000101",
    name: "Jamie Example",
    npi_type: "1",
    location_count: 2,
  },
  { npi: "1000000202", name: "Riley Sample", npi_type: "1", location_count: 3 },
];

function many(count: number): ProviderSummary[] {
  return Array.from({ length: count }, (_, index) => ({
    npi: String(2000000000 + index),
    name: `Provider ${index}`,
    npi_type: "1",
    location_count: 1,
  }));
}

async function search(text = "e"): Promise<void> {
  fireEvent.change(screen.getByLabelText("Search providers"), {
    target: { value: text },
  });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  await screen.findByRole("table", { name: "Search results" });
}

function resultRow(name: string): HTMLElement {
  const table = screen.getByRole("table", { name: "Search results" });
  return within(table).getByText(name).closest("tr") as HTMLElement;
}

function cart(): HTMLElement {
  return screen.getByRole("list", { name: "Providers in this audit" });
}

function createButton(): HTMLElement {
  return screen.getByRole("button", { name: "Create audit" });
}

beforeEach(() => {
  push.mockReset();
});

describe("new audit", () => {
  it("B1 adding the same provider twice keeps it once", async () => {
    render(
      <NewAuditForm
        api={fakeApi({ searchProviders: vi.fn(async () => PROVIDERS) })}
      />,
    );
    await search();
    fireEvent.click(
      within(resultRow("Jamie Example")).getByRole("button", { name: "Add" }),
    );
    const again = within(resultRow("Jamie Example")).getByRole("button", {
      name: "Added",
    });
    expect(again).toBeDisabled();
    fireEvent.click(again);
    expect(within(cart()).getAllByRole("listitem")).toHaveLength(1);
  });

  it("B2 Create audit is disabled until name and cart are filled", async () => {
    render(
      <NewAuditForm
        api={fakeApi({ searchProviders: vi.fn(async () => PROVIDERS) })}
      />,
    );
    expect(createButton()).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Audit name"), {
      target: { value: "Week 1" },
    });
    expect(createButton()).toBeDisabled(); // empty cart
    await search();
    fireEvent.click(
      within(resultRow("Riley Sample")).getByRole("button", { name: "Add" }),
    );
    expect(createButton()).toBeEnabled();
    fireEvent.change(screen.getByLabelText("Audit name"), {
      target: { value: "   " },
    });
    expect(createButton()).toBeDisabled();
  });

  it("B3 a 422 NOT_IN_DIRECTORY shows the message and keeps the cart", async () => {
    const createAudit = vi.fn(async () => {
      throw new ApiError(
        422,
        "NOT_IN_DIRECTORY",
        "1 provider(s) not in the directory: ...0101",
        {
          unknown: ["...0101"],
        },
      );
    });
    render(
      <NewAuditForm
        api={fakeApi({
          searchProviders: vi.fn(async () => PROVIDERS),
          createAudit,
        })}
      />,
    );
    await search();
    fireEvent.click(
      within(resultRow("Jamie Example")).getByRole("button", { name: "Add" }),
    );
    fireEvent.change(screen.getByLabelText("Audit name"), {
      target: { value: "Week 1" },
    });
    fireEvent.click(createButton());
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "not in the directory: ...0101",
    );
    expect(within(cart()).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByLabelText("Audit name")).toHaveValue("Week 1");
    expect(push).not.toHaveBeenCalled();
  });

  it("B4 a 201 goes to the audit page; the body is the name and the cart in order", async () => {
    const createAudit = vi.fn(async () => ({
      audit_id: "aud-1",
      name: "Week 1",
      gold_version: "g",
      representation: "HPHC",
      created_by: "tester",
      created_at: "2026-12-05T10:00:00Z",
      batches: [],
    }));
    render(
      <NewAuditForm
        api={fakeApi({
          searchProviders: vi.fn(async () => PROVIDERS),
          createAudit,
        })}
      />,
    );
    await search();
    fireEvent.click(
      within(resultRow("Riley Sample")).getByRole("button", { name: "Add" }),
    );
    fireEvent.click(
      within(resultRow("Jamie Example")).getByRole("button", { name: "Add" }),
    );
    fireEvent.change(screen.getByLabelText("Audit name"), {
      target: { value: " Week 1 " },
    });
    fireEvent.click(createButton());
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/audits/aud-1"));
    expect(createAudit).toHaveBeenCalledWith({
      name: "Week 1",
      npis: ["1000000202", "1000000101"],
    });
  });

  it("Remove takes a provider out of the cart", async () => {
    render(
      <NewAuditForm
        api={fakeApi({ searchProviders: vi.fn(async () => PROVIDERS) })}
      />,
    );
    await search();
    fireEvent.click(
      within(resultRow("Jamie Example")).getByRole("button", { name: "Add" }),
    );
    fireEvent.click(
      within(cart()).getByRole("button", { name: "Remove Jamie Example" }),
    );
    expect(
      screen.queryByRole("list", { name: "Providers in this audit" }),
    ).toBeNull();
    expect(
      within(resultRow("Jamie Example")).getByRole("button", { name: "Add" }),
    ).toBeEnabled();
  });

  it("the cart stops at 100 providers", async () => {
    render(
      <NewAuditForm
        api={fakeApi({ searchProviders: vi.fn(async () => many(101)) })}
      />,
    );
    await search();
    for (let index = 0; index < 100; index += 1) {
      fireEvent.click(
        within(resultRow(`Provider ${index}`)).getByRole("button", {
          name: "Add",
        }),
      );
    }
    expect(within(cart()).getAllByRole("listitem")).toHaveLength(100);
    expect(
      within(resultRow("Provider 100")).getByRole("button", { name: "Add" }),
    ).toBeDisabled();
    expect(screen.getByText(/at most 100 providers/i)).toBeInTheDocument();
  });

  it("a search that fails with 503 shows the not-reachable message", async () => {
    const searchProviders = vi.fn(async () => {
      throw new ApiError(503, "API_UNAVAILABLE", "x");
    });
    render(<NewAuditForm api={fakeApi({ searchProviders })} />);
    fireEvent.change(screen.getByLabelText("Search providers"), {
      target: { value: "e" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The service is not reachable, try again",
    );
  });
});
