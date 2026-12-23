// SPDX-License-Identifier: Apache-2.0
import type { ReactNode } from "react";
import { RelativeTime } from "./RelativeTime";
import { StatusMark } from "./StatusMark";
import type { StatusKind } from "./status";
import "./primitives.css";

export type ListRowProps = {
  statusKind: StatusKind;
  statusValue: string;
  statusLabel?: string;
  title: ReactNode;
  detail?: ReactNode;
  avatar?: ReactNode;
  at?: string;
  now?: number;
  selected?: boolean;
  className?: string;
};

/**
 * Shared compact list row layout (#226): status mark, primary title, secondary detail line,
 * optional Agent avatar, and relative timestamp aligned right.
 *
 * Keyboard & a11y: purely presentational; wrap inside a `<Button unstyled>` or `<a>` so the
 * whole row acts as a single keyboard target with one accessible name.
 */
export function ListRow({
  statusKind,
  statusValue,
  statusLabel,
  title,
  detail,
  avatar,
  at,
  now,
  selected,
  className,
}: ListRowProps) {
  const classes = ["ui-list-row", className ?? ""].filter(Boolean).join(" ");
  return (
    <span className={classes} data-selected={selected ? "true" : undefined}>
      <StatusMark kind={statusKind} value={statusValue} label={statusLabel} className="ui-list-row-mark" />
      <span className="ui-list-row-text">
        <span className="ui-list-row-title">{title}</span>
        {detail && <span className="ui-list-row-detail">{detail}</span>}
      </span>
      {avatar && <span className="ui-list-row-avatar">{avatar}</span>}
      {at && <RelativeTime at={at} now={now} className="ui-list-row-time" />}
    </span>
  );
}
