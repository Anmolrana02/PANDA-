// Spec P2 A5/A6 and spec 09 P2-2: the words shown to people.
import { describe, expect, it } from "vitest";

import {
  batchStateLabel,
  confidenceLabel,
  dateTimeLabel,
  decisionLabel,
  fieldLabel,
  outcomeLabel,
  percentLabel,
  reviewStateLabel,
  routeLabel,
  ruleOriginLabel,
  stagedKindLabel,
} from "@/lib/labels";

describe("A5 labels", () => {
  it.each([
    ["CONFIRMED", "No change recommended"],
    ["DISCREPANCY", "Change recommended"],
    ["CANNOT_BE_VERIFIED", "Cannot be verified"],
    ["FATAL_FLAW", "Fatal flaw"],
  ] as const)("outcome %s", (value, text) => {
    expect(outcomeLabel(value)).toBe(text);
  });

  it.each([
    ["ACCEPT", "Accept recommendation"],
    ["MODIFY", "Modify value"],
    ["OUTREACH", "Flag for outreach"],
    ["ESCALATE", "Escalate"],
  ] as const)("decision %s", (value, text) => {
    expect(decisionLabel(value)).toBe(text);
  });

  it.each([
    ["NEEDS_REVIEW", "Needs review"],
    ["COMPLETED", "Completed"],
    ["FLAGGED_FOR_OUTREACH", "Flagged for outreach"],
    ["ESCALATED", "Escalated"],
    ["NO_ACTION_NEEDED", "No action needed"],
  ] as const)("review state %s", (value, text) => {
    expect(reviewStateLabel(value)).toBe(text);
  });

  it.each([
    ["CLIENT_RULE", "Rule from client"],
    ["TEAM_RULE", "Rule from PANDA team"],
    ["PENDING_MENTOR", "No rule yet"],
  ] as const)("rule origin %s", (value, text) => {
    expect(ruleOriginLabel(value)).toBe(text);
  });

  it("field names: underscores to spaces, first letter capital", () => {
    expect(fieldLabel("accepting_new_patients")).toBe("Accepting new patients");
    expect(fieldLabel("npi_type")).toBe("Npi type");
    expect(fieldLabel("phone")).toBe("Phone");
  });
});

describe("A6 confidence", () => {
  it("whole percent, or Not scored", () => {
    expect(confidenceLabel(0.835)).toBe("84%");
    expect(confidenceLabel(null)).toBe("Not scored");
    expect(confidenceLabel(1)).toBe("100%");
    expect(confidenceLabel(0)).toBe("0%");
  });

  it("percentLabel for coverage", () => {
    expect(percentLabel(0.85)).toBe("85%");
    expect(percentLabel(0.7)).toBe("70%");
  });
});

describe("09 P2-2 route and staged kind labels", () => {
  it.each([
    ["auto_confirm", "Auto-confirmed"],
    ["needs_review", "Needs review"],
    ["provider_outreach", "Provider outreach"],
    ["escalate", "Escalated: low confidence"],
    ["fatal", "Fatal flaw"],
    ["expert", "Expert review needed"],
  ] as const)("route %s", (value, text) => {
    expect(routeLabel(value)).toBe(text);
  });

  it.each([
    ["REVIEW", "Review change"],
    ["VERIFY", "Verify value"],
    ["OUTREACH", "Contact provider"],
    ["ESCALATE", "Escalate"],
  ] as const)("staged kind %s", (value, text) => {
    expect(stagedKindLabel(value)).toBe(text);
  });

  it("an unknown value is shown as it is, never hidden", () => {
    expect(routeLabel("something_new")).toBe("something_new");
  });
});

describe("P2 Part B: batch states and times", () => {
  it.each([
    ["OPEN", "Open"],
    ["ASSIGNED", "Assigned"],
    ["IN_PROGRESS", "In progress"],
    ["REVIEWER_DECIDED", "Reviewer decided"],
    ["EXPERT_REVIEW", "Expert review"],
    ["CLOSED", "Closed"],
  ] as const)("batch state %s", (value, text) => {
    expect(batchStateLabel(value)).toBe(text);
  });

  it("dateTimeLabel gives a readable date with the year", () => {
    const text = dateTimeLabel("2026-12-05T10:30:00Z");
    expect(text).toMatch(/2026/);
    expect(dateTimeLabel("not a date")).toBe("not a date");
  });
});
