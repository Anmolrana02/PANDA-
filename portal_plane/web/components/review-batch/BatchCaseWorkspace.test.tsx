// @vitest-environment jsdom
// Spec P2 Part C: the review workspace (C1 waiting states, C2 saving, C3 late
// answers, C4 unsaved text, C5 read only, C6 errors, C10, 09 P2-2 header).
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { BatchCaseWorkspace } from "@/components/review-batch/BatchCaseWorkspace";
import {
  ApiError,
  type Batch,
  type CaseFields,
  type PandaApi,
  type SavedAction,
} from "@/lib/api";
import { fakeApi } from "@/test-utils/fakeApi";
import {
  batch,
  deferred,
  finding,
  readyCase,
  waitingCase,
} from "@/test-utils/reviewFixtures";

vi.mock("next/navigation", () => ({ useParams: () => ({ batchId: "bat-1" }) }));

const POLL_MS = 20;
const sleep = (ms: number) => new Promise((done) => setTimeout(done, ms));

const CASE_B = readyCase({
  case_id: "case-b",
  npi: "1000000002",
  findings: [
    finding({
      finding_key: "gender|HPHC|PROVIDER",
      field: "gender",
      outcome: "CONFIRMED",
    }),
  ],
});

function renderWorkspace(calls: Partial<PandaApi>) {
  const api = fakeApi({
    getBatch: vi.fn(async () => batch()),
    getHistory: vi.fn(async () => []),
    ...calls,
  });
  render(<BatchCaseWorkspace api={api} pollMs={POLL_MS} />);
  return api;
}

function providers() {
  return screen.getByRole("navigation", { name: "Providers" });
}

function findingsTable() {
  return screen.getByRole("table", { name: "Findings" });
}

describe("review workspace", () => {
  it("top bar shows audit, batch, state, assignee and progress", async () => {
    renderWorkspace({ getCaseFields: vi.fn(async () => readyCase()) });
    const bar = await screen.findByRole("region", { name: "Batch" });
    await waitFor(() => expect(bar).toHaveTextContent("Week 1"));
    expect(bar).toHaveTextContent("Batch 1");
    expect(bar).toHaveTextContent("Assigned");
    expect(bar).toHaveTextContent("tester");
    expect(bar).toHaveTextContent("0 of 2 providers done");
    expect(
      within(bar).queryByRole("button", { name: "Take batch" }),
    ).not.toBeInTheDocument();
  });

  it("spec 10 C6 a named provider shows only the last four NPI digits", async () => {
    renderWorkspace({ getCaseFields: vi.fn(async () => readyCase()) });
    const first = await within(
      await screen.findByRole("navigation", { name: "Providers" }),
    ).findByRole("button", { name: /Alex Doe/ });
    expect(first).toHaveTextContent("NPI ••0001");
    expect(first).not.toHaveTextContent("1000000001");
  });

  it("spec 10 C6 a fully actioned provider shows a Done badge", async () => {
    const answer = batch();
    answer.cases[0] = { ...answer.cases[0], fully_actioned: true };
    renderWorkspace({
      getBatch: vi.fn(async () => answer),
      getCaseFields: vi.fn(async () => readyCase()),
    });
    const first = await within(
      await screen.findByRole("navigation", { name: "Providers" }),
    ).findByRole("button", { name: /Alex Doe/ });
    expect(within(first).getByText("Done")).toHaveAttribute("data-tone", "ok");
  });

  it("spec 10 C6 the route badge shows the route words", async () => {
    renderWorkspace({
      getCaseFields: vi.fn(async () => readyCase({ route: "expert" })),
    });
    const header = await screen.findByRole("region", { name: "Case summary" });
    expect(within(header).getByText("Expert review needed")).toHaveAttribute(
      "data-tone",
      "expert",
    );
  });

  it("C10 a provider without a name shows the NPI instead; done marks follow fully_actioned", async () => {
    const answer = batch();
    answer.cases[0] = { ...answer.cases[0], name: null, fully_actioned: true };
    renderWorkspace({
      getBatch: vi.fn(async () => answer),
      getCaseFields: vi.fn(async () => readyCase()),
    });
    const first = await within(
      await screen.findByRole("navigation", {
        name: "Providers",
      }),
    ).findByRole("button", { name: /0001/ });
    expect(first).toHaveTextContent("••0001"); // spec 10 C2: last four only
    expect(first).not.toHaveTextContent("1000000001");
    expect(first).toHaveTextContent("Done");
    expect(first).not.toHaveTextContent("Alex Doe");
    const second = within(providers()).getByRole("button", {
      name: /Blake Roe/,
    });
    expect(second).not.toHaveTextContent("Done");
  });

  it("C12 the case header shows route, score, coverage and decisions needed", async () => {
    renderWorkspace({
      getCaseFields: vi.fn(async () => readyCase({ staged_count: 5 })),
    });
    const header = await screen.findByRole("region", { name: "Case summary" });
    expect(header).toHaveTextContent("Needs review");
    expect(header).toHaveTextContent("70%");
    expect(header).toHaveTextContent("85%");
    expect(header).toHaveTextContent("5 findings need a decision");
  });

  it("C13 an unscored case shows Not scored; one decision reads in the singular", async () => {
    renderWorkspace({
      getCaseFields: vi.fn(async () =>
        readyCase({ case_score: null, staged_count: 1 }),
      ),
    });
    const header = await screen.findByRole("region", { name: "Case summary" });
    expect(header).toHaveTextContent("Not scored");
    expect(header).toHaveTextContent("1 finding needs a decision");
  });

  it("C5 pending asks again until ready, then stops", async () => {
    const getCaseFields = vi
      .fn<(caseId: string) => Promise<CaseFields>>()
      .mockResolvedValueOnce(
        waitingCase("pending", { pending_step: "worker_on_it" }),
      )
      .mockResolvedValue(readyCase());
    renderWorkspace({ getCaseFields });
    expect(
      await screen.findByText("The agent is working on it"),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("table", { name: "Findings" }),
    ).toBeVisible();
    await act(() => sleep(POLL_MS * 4));
    expect(getCaseFields).toHaveBeenCalledTimes(2);
  });

  it("each pending step has its own words", async () => {
    const getCaseFields = vi
      .fn<(caseId: string) => Promise<CaseFields>>()
      .mockResolvedValueOnce(
        waitingCase("pending", { pending_step: "start_being_tried" }),
      )
      .mockResolvedValueOnce(
        waitingCase("pending", { pending_step: "waiting_for_worker" }),
      )
      .mockResolvedValue(
        waitingCase("pending", { pending_step: "results_arriving" }),
      );
    renderWorkspace({ getCaseFields });
    expect(await screen.findByText("Starting the case")).toBeInTheDocument();
    expect(await screen.findByText("Waiting for a worker")).toBeInTheDocument();
    expect(await screen.findByText("Results are arriving")).toBeInTheDocument();
  });

  it("C6 failed shows the reason and Retry, and does not poll", async () => {
    const getCaseFields = vi.fn(async () =>
      waitingCase("failed", { failure_reason: "dispatch gave up" }),
    );
    renderWorkspace({ getCaseFields });
    expect(await screen.findByText("dispatch gave up")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
    await act(() => sleep(POLL_MS * 4));
    expect(getCaseFields).toHaveBeenCalledTimes(1);
  });

  it("Retry sends the case again; a pending answer starts polling", async () => {
    const getCaseFields = vi
      .fn<(caseId: string) => Promise<CaseFields>>()
      .mockResolvedValueOnce(
        waitingCase("failed", { failure_reason: "dispatch gave up" }),
      )
      .mockResolvedValue(readyCase());
    const retryCase = vi.fn(async () =>
      waitingCase("pending", { pending_step: "start_being_tried" }),
    );
    renderWorkspace({ getCaseFields, retryCase });
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(retryCase).toHaveBeenCalledWith("case-a");
    expect(await screen.findByText("Starting the case")).toBeInTheDocument();
    expect(
      await screen.findByRole("table", { name: "Findings" }),
    ).toBeVisible();
  });

  it("not in the directory shows its message, no Retry, no polling", async () => {
    const getCaseFields = vi.fn(async () => waitingCase("not_in_directory"));
    renderWorkspace({ getCaseFields });
    expect(
      await screen.findByText("This provider is not in the directory"),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retry" }),
    ).not.toBeInTheDocument();
    await act(() => sleep(POLL_MS * 4));
    expect(getCaseFields).toHaveBeenCalledTimes(1);
  });

  it("picking another provider stops the first one's polling", async () => {
    const getCaseFields = vi.fn(async (caseId: string) =>
      caseId === "case-a"
        ? waitingCase("pending", { pending_step: "worker_on_it" })
        : CASE_B,
    );
    renderWorkspace({ getCaseFields });
    await screen.findByText("The agent is working on it");
    fireEvent.click(
      within(providers()).getByRole("button", { name: /Blake Roe/ }),
    );
    await screen.findByRole("button", { name: "Gender" });
    const before = getCaseFields.mock.calls.length;
    await act(() => sleep(POLL_MS * 4));
    expect(getCaseFields.mock.calls.length).toBe(before);
  });

  it("C2 a save updates the finding and progress from the answer", async () => {
    const saved: SavedAction = {
      finding: finding({
        review_state: "COMPLETED",
        latest_action: {
          decision: "ACCEPT",
          decided_value: null,
          feedback: null,
          reviewer: "tester",
          created_at: "2026-12-05T12:00:00Z",
        },
      }),
      progress: { done: 1, total: 2 },
    };
    const pending = deferred<SavedAction>();
    const saveAction = vi.fn(() => pending.promise);
    renderWorkspace({
      getCaseFields: vi.fn(async () => readyCase()),
      saveAction,
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "Accept recommendation" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    expect(saveAction).toHaveBeenCalledWith("case-a", {
      finding_key: "degree|HPHC|PROVIDER",
      decision: "ACCEPT",
      decided_value: null,
      feedback: null,
    });
    // nothing changes before the answer
    expect(findingsTable()).toHaveTextContent("Needs review");
    expect(screen.getByRole("region", { name: "Batch" })).toHaveTextContent(
      "0 of 2 providers done",
    );
    await act(async () => pending.resolve(saved));
    await waitFor(() => expect(findingsTable()).toHaveTextContent("Completed"));
    expect(screen.getByRole("region", { name: "Batch" })).toHaveTextContent(
      "1 of 2 providers done",
    );
  });

  it("C7 a slow save for provider A never changes provider B's screen", async () => {
    const pending = deferred<SavedAction>();
    let batchCalls = 0;
    const getBatch = vi.fn(async (): Promise<Batch> => {
      batchCalls += 1;
      return batch();
    });
    renderWorkspace({
      getBatch,
      getCaseFields: vi.fn(async (caseId: string) =>
        caseId === "case-a" ? readyCase() : CASE_B,
      ),
      saveAction: vi.fn(() => pending.promise),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Escalate" }));
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    fireEvent.click(
      within(providers()).getByRole("button", { name: /Blake Roe/ }),
    );
    await screen.findByRole("button", { name: "Gender" });
    await waitFor(() => expect(batchCalls).toBeGreaterThan(1));
    await act(async () =>
      pending.resolve({
        finding: finding({ review_state: "ESCALATED" }),
        progress: { done: 1, total: 2 },
      }),
    );
    await act(() => sleep(10));
    expect(findingsTable()).toHaveTextContent("Gender");
    expect(findingsTable()).not.toHaveTextContent("Degree");
    expect(findingsTable()).not.toHaveTextContent("Escalated");
    expect(screen.getByRole("region", { name: "Batch" })).toHaveTextContent(
      "0 of 2 providers done",
    );
  });

  it("C8 a 409 BATCH_READ_ONLY makes the page read only with the message", async () => {
    renderWorkspace({
      getCaseFields: vi.fn(async () => readyCase()),
      saveAction: vi.fn(async () => {
        throw new ApiError(409, "BATCH_READ_ONLY", "the batch is closed");
      }),
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "Accept recommendation" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    expect(await screen.findByText("the batch is closed")).toBeInTheDocument();
    for (const name of [
      "Accept recommendation",
      "Modify value",
      "Flag for outreach",
      "Escalate",
    ]) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
  });

  it("C6 a 503 on save shows the not-reachable words near the form", async () => {
    renderWorkspace({
      getCaseFields: vi.fn(async () => readyCase()),
      saveAction: vi.fn(async () => {
        throw new ApiError(503, "STORE_UNAVAILABLE", "store down");
      }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Escalate" }));
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    const panel = screen.getByRole("region", { name: "Finding details" });
    expect(await within(panel).findByRole("alert")).toHaveTextContent(
      "The service is not reachable, try again",
    );
    expect(screen.getByRole("button", { name: "Escalate" })).toBeEnabled();
  });

  it("an OPEN batch is read only until it is taken", async () => {
    const takeBatch = vi.fn(async () => batch());
    renderWorkspace({
      getBatch: vi.fn(async () => batch({ state: "OPEN", assignee: null })),
      getCaseFields: vi.fn(async () => readyCase()),
      takeBatch,
    });
    expect(
      await screen.findByText("Take this batch to start reviewing"),
    ).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Batch" })).toHaveTextContent(
      "Not assigned",
    );
    expect(
      await screen.findByRole("button", { name: "Escalate" }),
    ).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Take batch" }));
    expect(takeBatch).toHaveBeenCalledWith("bat-1");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Escalate" })).toBeEnabled(),
    );
    expect(
      screen.queryByText("Take this batch to start reviewing"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Take batch" }),
    ).not.toBeInTheDocument();
  });

  it("Previous and Next follow the table order; switching drops unsaved text", async () => {
    const second = finding({
      finding_key: "license_number|HPHC|PROVIDER",
      field: "license_number",
    });
    renderWorkspace({
      getCaseFields: vi.fn(async () =>
        readyCase({ findings: [finding(), second] }),
      ),
    });
    await screen.findByRole("heading", { name: "Degree" });
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Modify value" }));
    fireEvent.change(screen.getByLabelText("New value"), {
      target: { value: "draft" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByRole("heading", { name: "License number" });
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    await screen.findByRole("heading", { name: "Degree" });
    expect(screen.queryByLabelText("New value")).not.toBeInTheDocument();
  });

  it("a batch refresh that arrives after a save keeps the save's progress", async () => {
    const refresh = deferred<Batch>();
    const getBatch = vi
      .fn<(batchId: string) => Promise<Batch>>()
      .mockResolvedValueOnce(batch())
      .mockReturnValueOnce(refresh.promise);
    renderWorkspace({
      getBatch,
      getCaseFields: vi.fn(async (caseId: string) =>
        caseId === "case-a" ? readyCase() : CASE_B,
      ),
      saveAction: vi.fn(async () => ({
        finding: CASE_B.findings[0],
        progress: { done: 1, total: 2 },
      })),
    });
    fireEvent.click(
      await within(
        await screen.findByRole("navigation", { name: "Providers" }),
      ).findByRole("button", { name: /Blake Roe/ }),
    );
    await screen.findByRole("button", { name: "Gender" });
    fireEvent.click(screen.getByRole("button", { name: "Escalate" }));
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    const bar = screen.getByRole("region", { name: "Batch" });
    await waitFor(() => expect(bar).toHaveTextContent("1 of 2 providers done"));
    await act(async () => refresh.resolve(batch()));
    expect(bar).toHaveTextContent("1 of 2 providers done");
  });

  it("a failed load of a provider offers Try again, which loads it again", async () => {
    const getCaseFields = vi
      .fn<(caseId: string) => Promise<CaseFields>>()
      .mockRejectedValueOnce(
        new ApiError(503, "STORE_UNAVAILABLE", "store down"),
      )
      .mockResolvedValue(readyCase());
    renderWorkspace({ getCaseFields });
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The service is not reachable, try again",
    );
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("table", { name: "Findings" }),
    ).toBeVisible();
    expect(getCaseFields).toHaveBeenCalledTimes(2);
  });

  it("an error loading the batch is shown", async () => {
    renderWorkspace({
      getBatch: vi.fn(async () => {
        throw new ApiError(404, "NOT_FOUND", "batch not found");
      }),
    });
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "batch not found",
    );
  });
});
