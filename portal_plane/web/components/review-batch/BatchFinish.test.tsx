// @vitest-environment jsdom
// Spec P2 Part D: finish batch and Expert Review on the review workspace.
import {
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
  type FinishedBatch,
  type PandaApi,
} from "@/lib/api";
import { fakeApi } from "@/test-utils/fakeApi";
import { batch, finding, readyCase } from "@/test-utils/reviewFixtures";

vi.mock("next/navigation", () => ({ useParams: () => ({ batchId: "bat-1" }) }));

const PHONE = '["phone","HPHC","PL-0001"]';
const DEGREE = '["degree","HPHC","provider"]';
const GENDER = '["gender","HPHC","provider"]';

const CASE_A = readyCase({
  findings: [
    finding({ finding_key: DEGREE, field: "degree" }),
    finding({ finding_key: PHONE, field: "phone", scope: "provider" }),
  ],
});
const CASE_B = readyCase({
  case_id: "case-b",
  npi: "1000000002",
  findings: [finding({ finding_key: GENDER, field: "gender" })],
});

function fieldsFor(caseId: string): CaseFields {
  return caseId === "case-a" ? CASE_A : CASE_B;
}

function renderWorkspace(calls: Partial<PandaApi>) {
  const api = fakeApi({
    getBatch: vi.fn(async () => batch({ state: "IN_PROGRESS" })),
    getCaseFields: vi.fn(async (caseId: string) => fieldsFor(caseId)),
    getHistory: vi.fn(async () => []),
    ...calls,
  });
  render(<BatchCaseWorkspace api={api} pollMs={20} />);
  return api;
}

async function confirmFinish() {
  fireEvent.click(await screen.findByRole("button", { name: "Finish batch" }));
  expect(screen.getByText("Finish this batch?")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Yes, finish" }));
}

function expertBatch(): Batch {
  return batch({ state: "EXPERT_REVIEW" });
}

describe("finish batch", () => {
  it("asks once; Cancel calls nothing, Yes finishes once", async () => {
    const finishBatch = vi.fn(async (): Promise<FinishedBatch> => ({
      batch: batch({ state: "CLOSED" }),
      expert_review_keys: [],
    }));
    renderWorkspace({ finishBatch });
    fireEvent.click(
      await screen.findByRole("button", { name: "Finish batch" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Finish this batch?")).not.toBeInTheDocument();
    expect(finishBatch).not.toHaveBeenCalled();
    await confirmFinish();
    await waitFor(() => expect(finishBatch).toHaveBeenCalledTimes(1));
    expect(finishBatch).toHaveBeenCalledWith("bat-1");
  });

  it("D1 a 409 lists the missing providers; clicking one selects it", async () => {
    const answer = batch({ state: "IN_PROGRESS" });
    answer.cases[1] = { ...answer.cases[1], name: null };
    renderWorkspace({
      getBatch: vi.fn(async () => answer),
      finishBatch: vi.fn(async () => {
        throw new ApiError(
          409,
          "BATCH_INCOMPLETE",
          "some findings still need a decision",
          {
            code: "BATCH_INCOMPLETE",
            message: "some findings still need a decision",
            missing: [
              {
                case_id: "case-a",
                report_missing: false,
                keys: [PHONE, DEGREE],
              },
              { case_id: "case-b", report_missing: true, keys: [] },
            ],
          },
        );
      }),
    });
    await screen.findByRole("button", { name: "Degree" });
    await confirmFinish();
    const list = await screen.findByRole("list", { name: "Still to do" });
    const items = within(list).getAllByRole("button");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Alex Doe");
    expect(items[0]).toHaveTextContent("2 findings without a decision");
    expect(items[1]).toHaveTextContent("••0002"); // spec 10 C2: last four only
    expect(items[1]).toHaveTextContent("no report yet");

    fireEvent.click(items[1]);
    expect(await screen.findByRole("button", { name: "Gender" })).toBeVisible();
    fireEvent.click(
      within(screen.getByRole("list", { name: "Still to do" })).getAllByRole(
        "button",
      )[0],
    );
    // the first missing finding of provider A is selected
    expect(
      await screen.findByRole("heading", { name: "Phone" }),
    ).toBeInTheDocument();
  });

  it("D2 an EXPERT_REVIEW answer shows the banner with links; others read only; no Escalate", async () => {
    const getCaseFields = vi.fn(async (caseId: string) =>
      caseId === "case-a"
        ? readyCase({
            findings: [
              finding({
                finding_key: DEGREE,
                field: "degree",
                editable: false,
                allowed_decisions: ["ACCEPT", "MODIFY", "OUTREACH"],
              }),
              finding({
                finding_key: PHONE,
                field: "phone",
                editable: true,
                allowed_decisions: ["ACCEPT", "MODIFY", "OUTREACH"],
              }),
            ],
          })
        : CASE_B,
    );
    renderWorkspace({
      getCaseFields,
      finishBatch: vi.fn(async () => ({
        batch: expertBatch(),
        expert_review_keys: [
          { case_id: "case-a", finding_key: PHONE },
          { case_id: "case-b", finding_key: GENDER },
        ],
      })),
    });
    await screen.findByRole("button", { name: "Degree" });
    await confirmFinish();
    const banner = await screen.findByRole("region", { name: "Expert review" });
    expect(banner).toHaveTextContent("Expert review: 2 findings to settle");
    const links = within(banner).getAllByRole("button");
    expect(links).toHaveLength(2);
    expect(links[0]).toHaveTextContent("Alex Doe");
    expect(links[0]).toHaveTextContent("Phone");
    expect(links[1]).toHaveTextContent("Blake Roe");
    expect(links[1]).toHaveTextContent("Gender");
    // D5: the selected case was loaded again after the finish
    await waitFor(() => expect(getCaseFields).toHaveBeenCalledTimes(2));

    // Degree (selected first) is not editable
    await screen.findByRole("heading", { name: "Degree" });
    expect(
      screen.getByRole("button", { name: "Accept recommendation" }),
    ).toBeDisabled();
    expect(
      screen.queryByRole("button", { name: "Escalate" }),
    ).not.toBeInTheDocument();

    fireEvent.click(links[0]);
    await screen.findByRole("heading", { name: "Phone" });
    expect(
      screen.getByRole("button", { name: "Accept recommendation" }),
    ).toBeEnabled();
  });

  it("an expert link for the other provider selects that provider and finding", async () => {
    renderWorkspace({
      finishBatch: vi.fn(async () => ({
        batch: expertBatch(),
        expert_review_keys: [{ case_id: "case-b", finding_key: GENDER }],
      })),
    });
    await screen.findByRole("button", { name: "Degree" });
    await confirmFinish();
    const banner = await screen.findByRole("region", { name: "Expert review" });
    expect(banner).toHaveTextContent("Expert review: 1 finding to settle");
    fireEvent.click(within(banner).getByRole("button"));
    expect(
      await screen.findByRole("heading", { name: "Gender" }),
    ).toBeInTheDocument();
  });

  it("an EXPERT_REVIEW batch opened later shows the banner without the list", async () => {
    renderWorkspace({ getBatch: vi.fn(async () => expertBatch()) });
    const banner = await screen.findByRole("region", { name: "Expert review" });
    expect(banner).toHaveTextContent(
      "Expert review: settle the escalated findings",
    );
    expect(
      screen.getByRole("button", { name: "Finish batch" }),
    ).toBeInTheDocument();
  });

  it("a finish that closes the batch shows the closed banner and reloads the case", async () => {
    const getCaseFields = vi.fn(async (caseId: string) => fieldsFor(caseId));
    renderWorkspace({
      getCaseFields,
      finishBatch: vi.fn(async () => ({
        batch: batch({ state: "CLOSED" }),
        expert_review_keys: [],
      })),
    });
    await screen.findByRole("button", { name: "Degree" });
    await confirmFinish();
    expect(await screen.findByText("This batch is closed")).toBeInTheDocument();
    await waitFor(() => expect(getCaseFields).toHaveBeenCalledTimes(2));
    expect(
      screen.queryByRole("button", { name: "Finish batch" }),
    ).not.toBeInTheDocument();
  });

  it("D3 a CLOSED batch: banner, no Finish, form disabled", async () => {
    renderWorkspace({
      getBatch: vi.fn(async () => batch({ state: "CLOSED" })),
    });
    expect(await screen.findByText("This batch is closed")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Finish batch" }),
    ).not.toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "Modify value" }),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Escalate" })).toBeDisabled();
  });

  it("D4 an OPEN batch: Take shown, Finish hidden", async () => {
    renderWorkspace({
      getBatch: vi.fn(async () => batch({ state: "OPEN", assignee: null })),
    });
    expect(
      await screen.findByRole("button", { name: "Take batch" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Finish batch" }),
    ).not.toBeInTheDocument();
  });

  it("a 409 INVALID_STATE on finish shows its message", async () => {
    renderWorkspace({
      finishBatch: vi.fn(async () => {
        throw new ApiError(
          409,
          "INVALID_STATE",
          "this batch cannot be finished now",
        );
      }),
    });
    await screen.findByRole("button", { name: "Degree" });
    await confirmFinish();
    const bar = screen.getByRole("region", { name: "Batch" });
    expect(await within(bar).findByRole("alert")).toHaveTextContent(
      "this batch cannot be finished now",
    );
  });
});
