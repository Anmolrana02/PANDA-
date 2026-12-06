// Primary, secondary and expert buttons, 44 px tall (spec 10 A3, R3).
// Always a real <button>, or a link when `href` is given.
import Link from "next/link";
import type { ButtonHTMLAttributes, ReactNode } from "react";

export type ButtonVariant = "primary" | "secondary" | "expert";

const VARIANTS: Record<ButtonVariant, string> = {
  primary: "bg-teal text-white hover:bg-teal-dark",
  secondary: "border border-line-strong bg-white text-ink hover:bg-mist",
  expert: "border border-expert bg-white text-expert hover:bg-expert-bg",
};

const BASE =
  "inline-flex min-h-11 items-center justify-center rounded-[10px] px-4 text-sm font-semibold";

type Common = {
  variant?: ButtonVariant;
  className?: string;
  children: ReactNode;
};
type AsButton = Common &
  Omit<ButtonHTMLAttributes<HTMLButtonElement>, "className" | "children"> & {
    href?: undefined;
  };
type AsLink = Common & { href: string; "aria-label"?: string };

export function Button(props: AsButton | AsLink) {
  if (props.href !== undefined) {
    const { variant = "primary", className = "", children, href } = props;
    return (
      <Link
        href={href}
        aria-label={props["aria-label"]}
        className={`${BASE} ${VARIANTS[variant]} ${className}`}
      >
        {children}
      </Link>
    );
  }
  const { variant = "primary", className = "", children, ...rest } = props;
  return (
    <button
      type="button"
      {...rest}
      className={`${BASE} ${VARIANTS[variant]} ${className} disabled:cursor-not-allowed disabled:opacity-50`}
    >
      {children}
    </button>
  );
}
