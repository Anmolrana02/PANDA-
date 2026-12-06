// @vitest-environment jsdom
// Spec P2 Part C: the evidence panel and decision form (C2-C4, C9, C11, history).
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  CaseDetailEvidencePanel,
  type SaveResult,
} from "@/components/review-batch/CaseDetailEvidencePanel";
import type { HistoryItem, ReviewFinding } from "@/lib/api";
import { fakeApi } from "@/test-utils/fakeApi";
import { finding, locationFinding, source } from "@/test-utils/reviewFixtures";

const DECISIONS = [
  "Accept recommendation",
  "Modify value",
  "Flag for outreach",
  "Escalate",
];

function renderPanel(
  item: ReviewFinding,
  {
    readOnly = false,
    history = [] as HistoryItem[],
    onSave = vi.fn(async (): Promise<SaveResult> => ({ kind: "saved" })),
  } = {},
) {
  const getHistory = vi.fn(async () => history);
  render(
    <CaseDetailEvidencePanel
      api={fakeApi({ getHistory })}
      caseId="case-a"
      finding={item}
      readOnly={readOnly}
      onSave={onSave}
      onPrevious={null}
      onNext={null}
    />,
  );
  return { getHistory, onSave };
}

describe("evidence panel", () => {
  it("shows the values, outcome, reason, confidence and rationale", async () => {
    renderPanel(locationFinding("phone", 1, { recommended_value: null }));
    const panel = screen.getByRole("region", { name: "Finding details" });
    expect(panel).toHaveTextContent("Phone");
    expect(panel).toHaveTextContent("HPHC");
    expect(panel).toHaveTextContent("Location 1 - 10 Main St, Springfield");
    expect(panel).toHaveTextContent("DO");
    expect(panel).toHaveTextContent("None");
    expect(panel).toHaveTextContent("Change recommended");
    expect(panel).toHaveTextContent("VALUE_MISMATCH");
    expect(panel).toHaveTextContent("84%");
    expect(panel).toHaveTextContent("Two sources disagree with the directory.");
    await screen.findByText("No decisions yet");
  });

  it("C2 enables only the allowed decisions", async () => {
    renderPanel(
      finding({ allowed_decisions: ["MODIFY", "OUTREACH", "ESCALATE"] }),
    );
    expect(
      screen.getByRole("button", { name: "Accept recommendation" }),
    ).toBeDisabled();
    for (const name of DECISIONS.slice(1)) {
      expect(screen.getByRole("button", { name })).toBeEnabled();
    }
    await screen.findByText("No decisions yet");
  });

  it("C3 Modify with a blank value keeps Save disabled", async () => {
    renderPanel(finding());
    fireEvent.click(screen.getByRole("button", { name: "Modify value" }));
    const save = screen.getByRole("button", { name: "Save decision" });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText("New value"), {
      target: { value: "   " },
    });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText("New value"), {
      target: { value: "MD" },
    });
    expect(save).toBeEnabled();
    await screen.findByText("No decisions yet");
  });

  it("C4 a finding that is not editable disables all four buttons", async () => {
    renderPanel(finding({ editable: false }));
    for (const name of DECISIONS) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
    await screen.findByText("No decisions yet");
  });

  it("read only disables all four buttons", async () => {
    renderPanel(finding(), { readOnly: true });
    for (const name of DECISIONS) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
    await screen.findByText("No decisions yet");
  });

  it("C9 a team rule shows its badge", async () => {
    renderPanel(finding({ rule_origin: "TEAM_RULE" }));
    expect(screen.getByText("Rule from PANDA team")).toBeInTheDocument();
    await screen.findByText("No decisions yet");
  });

  it("C11 a source link opens in a new tab without an opener", async () => {
    renderPanel(
      finding({
        sources: [
          source(),
          source({ source_id: "caqh", url: "", matches_directory: null }),
        ],
      }),
    );
    const table = screen.getByRole("table", { name: "Sources" });
    const link = within(table).getByRole("link");
    expect(link).toHaveAttribute("href", "https://example.test/nppes/0001");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("nppes");
    expect(rows[1]).toHaveTextContent("No");
    expect(rows[2]).toHaveTextContent("caqh");
    expect(rows[2]).toHaveTextContent("-");
    await screen.findByText("No decisions yet");
  });

  it("saving sends the decision, value and feedback", async () => {
    const { onSave } = renderPanel(finding());
    fireEvent.click(screen.getByRole("button", { name: "Modify value" }));
    fireEvent.change(screen.getByLabelText("New value"), {
      target: { value: "MD" },
    });
    fireEvent.change(screen.getByLabelText("Feedback (optional)"), {
      target: { value: "checked the board site" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith({
        finding_key: "degree|HPHC|PROVIDER",
        decision: "MODIFY",
        decided_value: "MD",
        feedback: "checked the board site",
      }),
    );
  });

  it("Accept sends no value and no feedback when the box is empty", async () => {
    const { onSave } = renderPanel(finding());
    fireEvent.click(
      screen.getByRole("button", { name: "Accept recommendation" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith({
        finding_key: "degree|HPHC|PROVIDER",
        decision: "ACCEPT",
        decided_value: null,
        feedback: null,
      }),
    );
  });

  it("an error from saving is shown near the form", async () => {
    renderPanel(finding(), {
      onSave: vi.fn(async (): Promise<SaveResult> => ({
        kind: "failed",
        message: "The service is not reachable, try again",
      })),
    });
    fireEvent.click(screen.getByRole("button", { name: "Escalate" }));
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The service is not reachable, try again",
    );
  });

  it("feedback is limited to 2000 characters", async () => {
    renderPanel(finding());
    expect(screen.getByLabelText("Feedback (optional)")).toHaveAttribute(
      "maxlength",
      "2000",
    );
    await screen.findByText("No decisions yet");
  });

  it("history lists earlier decisions in the API's order", async () => {
    const { getHistory } = renderPanel(finding(), {
      history: [
        {
          action_id: "act-1",
          stage: "REVIEW",
          decision: "ESCALATE",
          decided_value: null,
          feedback: "unsure",
          reviewer: "tester",
          created_at: "2026-12-05T10:00:00Z",
        },
        {
          action_id: "act-2",
          stage: "REVIEW",
          decision: "MODIFY",
          decided_value: "MD",
          feedback: null,
          reviewer: "tester",
          created_at: "2026-12-05T11:00:00Z",
        },
      ],
    });
    const list = await screen.findByRole("list", { name: "History" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Escalate");
    expect(items[0]).toHaveTextContent("unsure");
    expect(items[1]).toHaveTextContent("Modify value");
    expect(items[1]).toHaveTextContent("MD");
    expect(getHistory).toHaveBeenCalledWith("case-a", "degree|HPHC|PROVIDER");
  });
});
