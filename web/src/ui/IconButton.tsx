// SPDX-License-Identifier: Apache-2.0
import type { ButtonHTMLAttributes, ReactNode, Ref } from "react";
import "./primitives.css";

export type IconButtonProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children" | "aria-label"> & {
  /** Required accessible name announced to screen readers and shown as default tooltip. */
  label: string;
  /** Toggle state for toolbar/inspector buttons. */
  pressed?: boolean;
  /** Optional formatted keyboard shortcut appended to the tooltip and `aria-keyshortcuts`. */
  shortcut?: string;
  "data-state"?: string;
  ref?: Ref<HTMLButtonElement>;
  children: ReactNode;
};

/**
 * Shared square icon-only button (#226).
 *
 * Keyboard & a11y: always requires an explicit `label` mapped to `aria-label` (and `title`),
 * forwards `pressed` to `aria-pressed`, and exposes native focus outline and Enter/Space activation.
 */
export function IconButton({
  label,
  pressed,
  shortcut,
  title,
  className,
  type = "button",
  children,
  ...props
}: IconButtonProps) {
  const classes = ["ui-icon-button", className ?? ""].filter(Boolean).join(" ");
  const tooltip = title ?? (shortcut ? `${label} (${shortcut})` : label);
  return (
    <button
      {...props}
      type={type}
      className={classes}
      aria-label={label}
      aria-pressed={pressed}
      aria-keyshortcuts={shortcut}
      title={tooltip}
    >
      {children}
    </button>
  );
}
