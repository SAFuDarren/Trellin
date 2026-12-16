// SPDX-License-Identifier: Apache-2.0
import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import "./loading-state.css";

/** Time before a pending load displays a visible "Still working…" reassurance. */
export const SLOW_LOADING_MS = 1800;

export type PlaceholderVariant = "line" | "title" | "pill" | "button" | "field" | "code" | "block" | "avatar";

/**
 * Returns true once `active` has remained true for at least `delayMs`.
 * Fires at most once per loading cycle so screen readers never receive repeated updates.
 */
export function useSlowPending(active: boolean, delayMs = SLOW_LOADING_MS): boolean {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!active) {
      setSlow(false);
      return;
    }
    const timer = window.setTimeout(() => setSlow(true), delayMs);
    return () => {
      window.clearTimeout(timer);
      setSlow(false);
    };
  }, [active, delayMs]);
  return active && slow;
}

/** Decorative neutral placeholder block. Always hidden from assistive technologies. */
export function PlaceholderBar({
  width,
  height,
  variant = "line",
  className,
}: {
  width?: string;
  height?: string;
  variant?: PlaceholderVariant;
  className?: string;
}) {
  const style: CSSProperties | undefined = width || height ? { width, height } : undefined;
  return (
    <span
      className={className ? `loading-block ${className}` : "loading-block"}
      data-variant={variant}
      aria-hidden="true"
      style={style}
    />
  );
}

/**
 * Marks a loading region with `aria-busy="true"` and emits at most one polite
 * `role="status"` message (visually hidden while fast, revealed once if slow).
 */
export function LoadingRegion({
  label,
  slowLabel,
  slowAfterMs = SLOW_LOADING_MS,
  announce = true,
  as = "div",
  className,
  ariaLabel,
  children,
}: {
  label?: string;
  slowLabel?: string;
  slowAfterMs?: number;
  announce?: boolean;
  as?: "div" | "section" | "ol";
  className?: string;
  ariaLabel?: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const slow = useSlowPending(true, slowAfterMs);
  const initialMessage = label ?? t("common.loading");
  const delayedMessage = slowLabel ?? t("common.stillWorking");
  const statusNode = announce ? (
    as === "ol" ? (
      <li
        className={slow ? "loading-slow-note" : "sr-only"}
        role="status"
        aria-live="polite"
        aria-atomic="true"
        data-loading-status="true"
      >
        {slow ? delayedMessage : initialMessage}
      </li>
    ) : (
      <p
        className={slow ? "loading-slow-note" : "sr-only"}
        role="status"
        aria-live="polite"
        aria-atomic="true"
        data-loading-status="true"
      >
        {slow ? delayedMessage : initialMessage}
      </p>
    )
  ) : slow ? (
    as === "ol" ? (
      <li className="loading-slow-note" aria-hidden="true">
        {delayedMessage}
      </li>
    ) : (
      <p className="loading-slow-note" aria-hidden="true">
        {delayedMessage}
      </p>
    )
  ) : null;

  if (as === "ol") {
    return (
      <ol
        className={className}
        aria-busy="true"
        aria-label={ariaLabel}
        data-loading-region="true"
        data-slow={slow ? "true" : undefined}
      >
        {statusNode}
        {children}
      </ol>
    );
  }
  if (as === "section") {
    return (
      <section
        className={className}
        aria-busy="true"
        aria-label={ariaLabel}
        data-loading-region="true"
        data-slow={slow ? "true" : undefined}
      >
        {statusNode}
        {children}
      </section>
    );
  }
  return (
    <div
      className={className}
      aria-busy="true"
      aria-label={ariaLabel}
      data-loading-region="true"
      data-slow={slow ? "true" : undefined}
    >
      {statusNode}
      {children}
    </div>
  );
}

/**
 * Shared error panel for failed surface reads with a single Retry button.
 */
export function LoadError({
  message,
  onRetry,
  retrying = false,
  retryLabel,
  announce = true,
  fill = false,
  className,
}: {
  message: string;
  onRetry?: () => void;
  retrying?: boolean;
  retryLabel?: string;
  announce?: boolean;
  fill?: boolean;
  className?: string;
}) {
  const { t } = useTranslation();
  return (
    <div
      className={className ? `load-error ${className}` : "load-error"}
      data-load-error="true"
      data-fill={fill ? "true" : undefined}
    >
      <p className="load-error-message" role={announce ? "alert" : undefined}>
        {message}
      </p>
      {onRetry && (
        <button
          type="button"
          className="button load-error-retry"
          disabled={retrying}
          aria-busy={retrying || undefined}
          onClick={onRetry}
        >
          {retrying ? t("common.loading") : (retryLabel ?? t("common.retry"))}
        </button>
      )}
    </div>
  );
}
