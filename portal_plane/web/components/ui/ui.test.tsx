// @vitest-environment jsdom
// Spec 10 A5: the shared look pieces.
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfidenceBar } from "@/components/ui/ConfidenceBar";
import { Notice } from "@/components/ui/Notice";
import { ProgressBar } from "@/components/ui/ProgressBar";

describe("ConfidenceBar", () => {
  it.each([
    [0.835, "84%", "teal"],
    [0.7, "70%", "amber"],
    [0.5, "50%", "red"],
  ] as const)("score %s shows %s with the %s fill", (score, text, color) => {
    render(<ConfidenceBar score={score} />);
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.getByTestId("confidence-fill")).toHaveAttribute(
      "data-color",
      color,
    );
  });

  it("unscored shows 'Not scored' and no bar", () => {
    render(<ConfidenceBar score={null} />);
    expect(screen.getByText("Not scored")).toBeInTheDocument();
    expect(screen.queryByTestId("confidence-fill")).toBeNull();
  });
});

describe("Button", () => {
  it("a disabled button cannot be clicked", () => {
    const onClick = vi.fn();
    render(
      <Button disabled onClick={onClick}>
        Save
      </Button>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(onClick).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("is a real button by default and a link with href", () => {
    const { rerender } = render(<Button>Go</Button>);
    expect(screen.getByRole("button", { name: "Go" })).toHaveAttribute(
      "type",
      "button",
    );
    rerender(<Button href="/audits/new">Go</Button>);
    expect(screen.getByRole("link", { name: "Go" })).toHaveAttribute(
      "href",
      "/audits/new",
    );
  });
});

describe("ProgressBar", () => {
  it("has the right aria values and label", () => {
    render(<ProgressBar value={7} max={20} label="7 of 20 providers done" />);
    const bar = screen.getByRole("progressbar", {
      name: "7 of 20 providers done",
    });
    expect(bar).toHaveAttribute("aria-valuenow", "7");
    expect(bar).toHaveAttribute("aria-valuemin", "0");
    expect(bar).toHaveAttribute("aria-valuemax", "20");
  });
});

describe("Notice", () => {
  it("error is an alert, info and ok are status", () => {
    render(
      <>
        <Notice tone="error">Broke</Notice>
        <Notice tone="info">FYI</Notice>
        <Notice tone="ok">Done</Notice>
      </>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Broke");
    expect(screen.getAllByRole("status")).toHaveLength(2);
  });
});

describe("Badge and Card", () => {
  it("badge shows its words and tone", () => {
    render(<Badge tone="expert">Escalated</Badge>);
    expect(screen.getByText("Escalated")).toHaveAttribute(
      "data-tone",
      "expert",
    );
  });

  it("card shows a title and an actions slot", () => {
    render(
      <Card title="Providers" actions={<button>Add</button>}>
        body
      </Card>,
    );
    expect(
      screen.getByRole("heading", { name: "Providers" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add" })).toBeInTheDocument();
    expect(screen.getByText("body")).toBeInTheDocument();
  });
});
