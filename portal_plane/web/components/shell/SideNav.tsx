"use client";
// The app shell's navigation (spec 10 B1): a 240 px ink sidebar that becomes
// a top bar below 768 px. The current page carries aria-current="page".

import Link from "next/link";
import { usePathname } from "next/navigation";

const NEW_AUDIT = "/audits/new";

function isCurrent(pathname: string, href: string): boolean {
  if (href === NEW_AUDIT) return pathname === NEW_AUDIT;
  // "Audits" covers the list, one audit and the review screens.
  return pathname !== NEW_AUDIT;
}

const LINKS = [
  { href: "/", label: "Audits" },
  { href: NEW_AUDIT, label: "New audit" },
] as const;

export function SideNav() {
  const pathname = usePathname();
  return (
    <aside className="flex flex-wrap items-center gap-x-6 gap-y-2 bg-ink px-5 py-3 md:sticky md:top-0 md:h-screen md:w-60 md:shrink-0 md:flex-col md:items-stretch md:gap-6 md:py-6">
      <div className="flex items-center gap-3">
        <span
          aria-hidden="true"
          className="flex size-9 items-center justify-center rounded-[10px] bg-teal font-display text-lg font-bold text-white"
        >
          P
        </span>
        <div>
          <p className="font-display text-lg leading-tight font-semibold text-white">
            PANDA
          </p>
          <p className="text-xs text-muted-on-ink">Directory review</p>
        </div>
      </div>
      <nav aria-label="Main" className="flex gap-1 md:flex-1 md:flex-col">
        {LINKS.map(({ href, label }) => {
          const current = isCurrent(pathname, href);
          return (
            <Link
              key={href}
              href={href}
              aria-current={current ? "page" : undefined}
              className={`flex min-h-11 items-center rounded-[10px] px-3 text-sm ${
                current
                  ? "bg-ink-2 font-bold text-white"
                  : "text-muted-on-ink hover:text-white"
              }`}
            >
              {label}
            </Link>
          );
        })}
      </nav>
      <p className="ml-auto text-sm text-muted-on-ink md:ml-0">Demo reviewer</p>
    </aside>
  );
}
