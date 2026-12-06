// A banner or message box (spec 10 A3). Errors are announced as alerts;
// the other tones as polite status messages.
import type { ReactNode } from "react";

export type NoticeTone = "info" | "warn" | "error" | "expert" | "ok";

const TONES: Record<NoticeTone, string> = {
  info: "border-teal/30 bg-teal-soft text-ink",
  warn: "border-warn/30 bg-warn-bg text-warn",
  error: "border-fatal/30 bg-fatal-bg text-fatal",
  expert: "border-expert/30 bg-expert-bg text-expert",
  ok: "border-ok/30 bg-ok-bg text-ok",
};

export function Notice({
  tone,
  children,
  className = "",
}: {
  tone: NoticeTone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={`rounded-[10px] border px-4 py-3 text-sm ${TONES[tone]} ${className}`}
    >
      {children}
    </div>
  );
}
