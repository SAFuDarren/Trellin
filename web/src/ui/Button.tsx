// SPDX-License-Identifier: Apache-2.0
import type { AnchorHTMLAttributes, ButtonHTMLAttributes, ReactNode, Ref } from "react";
import "./primitives.css";

export type ButtonVariant = "default" | "primary" | "danger" | "ghost";
export type ButtonSize = "default" | "compact";

type SharedButtonProps = {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  /** Keep only the caller's `className` so domain-styled rows/chips migrate without visual drift. */
  unstyled?: boolean;
  /** Visual state preview hook (used by the #gallery route to show hover/focus/pressed without interaction). */
  "data-state"?: string;
  children?: ReactNode;
};

type ButtonAsButton = SharedButtonProps &
  Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> & {
    href?: undefined;
    ref?: Ref<HTMLButtonElement>;
  };

type ButtonAsLink = SharedButtonProps &
  Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "children"> & {
    href: string;
    disabled?: boolean;
    ref?: Ref<HTMLAnchorElement>;
  };

export type ButtonProps = ButtonAsButton | ButtonAsLink;

function buttonClasses(variant: ButtonVariant, size: ButtonSize, unstyled: boolean, className?: string): string {
  if (unstyled) return className ?? "";
  return [
    "button",
    "ui-button",
    variant !== "default" ? `ui-button-${variant}` : "",
    size === "compact" ? "ui-button-compact" : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");
}

/**
 * Shared button primitive built on design tokens (#226).
 *
 * Keyboard & a11y: renders a native `<button type="button">` by default so Space/Enter activate
 * and focus rings stay native. When given `href`, renders an `<a>` without link underline so
 * navigation actions share button geometry; `disabled` on a link removes it from tab order via
 * `aria-disabled` and blocks clicks. `loading` sets `aria-busy` and blocks repeated activation.
 */
export function Button(props: ButtonProps) {
  const {
    variant = "default",
    size = "default",
    loading = false,
    unstyled = false,
    className,
    children,
    ...rest
  } = props;
  const classes = buttonClasses(variant, size, unstyled, className);

  if (typeof props.href === "string") {
    const { href, disabled, onClick, tabIndex, ref, ...linkProps } = rest as ButtonAsLink;
    const blocked = Boolean(disabled || loading);
    return (
      <a
        {...linkProps}
        ref={ref}
        href={blocked ? undefined : href}
        className={classes}
        aria-disabled={blocked || undefined}
        aria-busy={loading || undefined}
        tabIndex={blocked ? -1 : tabIndex}
        onClick={(event) => {
          if (blocked) {
            event.preventDefault();
            return;
          }
          onClick?.(event);
        }}
      >
        {children}
      </a>
    );
  }

  const { type = "button", disabled, ref, ...buttonProps } = rest as ButtonAsButton;
  return (
    <button
      {...buttonProps}
      ref={ref}
      type={type}
      className={classes}
      disabled={Boolean(disabled || loading)}
      aria-busy={loading || undefined}
    >
      {children}
    </button>
  );
}
