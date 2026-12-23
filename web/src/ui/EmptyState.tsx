// SPDX-License-Identifier: Apache-2.0
import type { ReactNode } from "react";
import { Button } from "./Button";

export type EmptyStateAction = { label: string; href: string } | { label: string; onClick: () => void };

/**
 * Shared empty or unavailable state (#226, #328).
 *
 * Keyboard & a11y: announces `title` via `role="status"`, followed by an optional reason and
 * one primary next step rendered with `Button`.
 */
export function EmptyState({
  title,
  reason,
  action,
  extra,
}: {
  title: ReactNode;
  reason?: ReactNode;
  action?: EmptyStateAction;
  extra?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <p className="empty-state-title" role="status">
        {title}
      </p>
      {reason && <p className="empty-state-reason">{reason}</p>}
      {action &&
        ("href" in action ? (
          <Button href={action.href}>{action.label}</Button>
        ) : (
          <Button onClick={action.onClick}>{action.label}</Button>
        ))}
      {extra}
    </div>
  );
}
