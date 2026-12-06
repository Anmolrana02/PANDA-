// A white panel with a thin border and 14 px corners (spec 10 A3).
import type { ReactNode } from "react";

export function Card({
  title,
  actions,
  className = "",
  children,
}: {
  title?: string;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section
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
