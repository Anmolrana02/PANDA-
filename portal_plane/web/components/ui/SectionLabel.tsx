// The small uppercase label above a list, e.g. "PROVIDERS" (spec 10 A3).
import type { ReactNode } from "react";

export function SectionLabel({ children }: { children: ReactNode }) {
  return (
    <p className="text-xs font-semibold tracking-[0.06em] text-muted uppercase">
      {children}
    </p>
  );
}
