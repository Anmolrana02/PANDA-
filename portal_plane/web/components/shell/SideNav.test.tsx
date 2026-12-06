// @vitest-environment jsdom
// Spec 10 B5: the sidebar marks the current page.
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SideNav } from "@/components/shell/SideNav";

const pathname = vi.fn<() => string>();
vi.mock("next/navigation", () => ({ usePathname: () => pathname() }));

describe("side navigation", () => {
  beforeEach(() => pathname.mockReset());

  it("shows PANDA, both links and the demo reviewer", () => {
    pathname.mockReturnValue("/");
    render(<SideNav />);
    expect(screen.getByText("PANDA")).toBeInTheDocument();
    expect(screen.getByText("Directory review")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Audits" })).toHaveAttribute(
      "href",
      "/",
    );
    expect(screen.getByRole("link", { name: "New audit" })).toHaveAttribute(
      "href",
      "/audits/new",
    );
    expect(screen.getByText("Demo reviewer")).toBeInTheDocument();
  });

  it.each([
    ["/", "Audits", "New audit"],
    ["/audits/aud-1", "Audits", "New audit"],
    ["/review/bat-1", "Audits", "New audit"],
    ["/audits/new", "New audit", "Audits"],
  ])("on %s only %s is the current page", (path, current, other) => {
    pathname.mockReturnValue(path);
    render(<SideNav />);
    expect(screen.getByRole("link", { name: current })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: other })).not.toHaveAttribute(
      "aria-current",
    );
  });
});
