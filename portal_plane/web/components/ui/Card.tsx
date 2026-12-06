// A white panel with a thin border and 14 px corners (spec 10 A3).
import type { ReactNode } from "react";

export function Card({
  title,
  actions,
  className = "",
  label,
  children,
}: {
  title?: string;
  actions?: ReactNode;
  className?: string;
  /** An accessible name, for a card that has no visible title. */
  label?: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-label={label}
      className={`rounded-[14px] border border-line bg-white p-5 ${className}`}
    >
      {(title || actions) && (
        <div className="mb-4 flex items-center justify-between gap-3">
          {title && (
            <h2 className="font-display text-lg font-semibold">{title}</h2>
          )}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}
