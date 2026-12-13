// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";
import { statusSpec, type Glyph, type StatusKind } from "./status";
import "./status-mark.css";

const ring = "M12 3a9 9 0 1 1 0 18 9 9 0 1 1 0-18Z";
const paths: Record<Glyph, string> = {
  circle: ring + "M12 7v10M12 7a5 5 0 0 1 0 10",
  running: "M21 12a9 9 0 1 1-9-9M16 4l1 .5M20 7l.5 1",
  clock: ring + "M12 7v5l3 2",
  dashed: "M9 3.5A9 9 0 0 0 3.5 9M3.5 15A9 9 0 0 0 9 20.5M15 20.5a9 9 0 0 0 5.5-5.5M20.5 9A9 9 0 0 0 15 3.5",
  review: "M12 2 22 12 12 22 2 12ZM12 8v5m0 3v.2",
  question: ring + "M9.2 9a3 3 0 1 1 5.3 2c-1 1-2.5 1.2-2.5 3M12 17v.1",
  refresh: "M20 5v6h-6M20 11a8 8 0 1 0-1 6",
  cross: ring + "M9 9l6 6m0-6-6 6",
  blocked: ring + "M6 6l12 12",
  return: "M9 4 3 10l6 6M3 10h11a6 6 0 0 1 6 6v3",
  check: ring + "M7.5 12l3 3 6-6",
  book: "M5 4h14v16l-7-4-7 4Z",
  switch: "M8 6h8a6 6 0 0 1 0 12H8A6 6 0 0 1 8 6Zm7 4a2 2 0 1 0 .01 0Z",
  pause: ring + "M9 9v6m6-6v6",
  stop: ring + "M9 9h6v6H9Z",
  record: "M4 5h16v4H4ZM6 9v10h12V9m-8 4h4",
  square: "M4 4h16v16H4Z",
  minus: ring + "M8 12h8",
};

// Noninteractive. Supply named when this is the only status text, otherwise
// the adjacent label or the enclosing control already names the state.
export function StatusMark({
  kind,
  value,
  label,
  named = false,
  className,
}: {
  kind: StatusKind;
  value: string;
  label?: string;
  named?: boolean;
  className?: string;
}) {
  const { t } = useTranslation();
  const spec = statusSpec(kind, value);
  const { glyph } = spec;
  return (
    <svg
      className={className ? "status-mark " + className : "status-mark"}
      viewBox="0 0 24 24"
      data-status-kind={kind}
      data-status={value}
      data-tone={spec.tone}
      data-glyph={glyph}
      role={named ? "img" : undefined}
      aria-label={named ? (label ?? t(spec.key)) : undefined}
      aria-hidden={named ? undefined : true}
      focusable="false"
    >
      <path d={paths[glyph]} />
    </svg>
  );
}
