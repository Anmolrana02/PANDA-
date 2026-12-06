// A small fully rounded label; the words are always in the children (spec 10 A3).
import type { ReactNode } from "react";

import type { BadgeTone } from "@/lib/labels";

const TONES: Record<BadgeTone, string> = {
  ok: "bg-ok-bg text-ok",
  warn: "bg-warn-bg text-warn",
  unknown: "bg-unknown-bg text-unknown",
  fatal: "bg-fatal-bg text-fatal",
  expert: "bg-expert-bg text-expert",
  teal: "bg-teal-soft text-teal",
  outline: "border border-line-strong bg-white text-muted",
};

export function Badge({
  tone,
  children,
}: {
  tone: BadgeTone;
  children: ReactNode;
}) {
  return (
    <span
      data-tone={tone}
      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}
