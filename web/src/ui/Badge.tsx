// SPDX-License-Identifier: Apache-2.0
import type { HTMLAttributes, ReactNode } from "react";
import "./primitives.css";

export type BadgeTone = "neutral" | "accent" | "ok" | "review" | "bad";

export type BadgeProps = HTMLAttributes<HTMLSpanElement> & {
  tone?: BadgeTone;
  children: ReactNode;
};

/**
 * Non-interactive compact status or metadata badge (#226).
 *
 * Keyboard & a11y: renders an inline `<span>` with text always present (never colour-only).
 * Do not attach click handlers; use `Button` for interactive chips.
 */
export function Badge({ tone = "neutral", className, children, ...props }: BadgeProps) {
  const classes = ["ui-badge", `ui-badge-${tone}`, className ?? ""].filter(Boolean).join(" ");
  return (
    <span {...props} className={classes}>
      {children}
    </span>
  );
}
