// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";

export function formatRelativeTime(language: string, at: string, now: number): string {
  const seconds = Math.round((Date.parse(at) - now) / 1000);
  const format = new Intl.RelativeTimeFormat(language, { numeric: "auto" });
  if (Math.abs(seconds) < 60) return format.format(seconds, "second");
  if (Math.abs(seconds) < 3600) return format.format(Math.round(seconds / 60), "minute");
  if (Math.abs(seconds) < 86400) return format.format(Math.round(seconds / 3600), "hour");
  return format.format(Math.round(seconds / 86400), "day");
}

export function formatElapsedTime(at: string, now: number): string {
  const totalSeconds = Math.max(0, Math.floor((now - Date.parse(at)) / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  const pad = (value: number) => String(value).padStart(2, "0");
  return hours > 0 ? `${hours}:${pad(minutes)}:${pad(seconds)}` : `${minutes}:${pad(seconds)}`;
}

/**
 * Shared semantic `<time>` primitive showing relative time (or elapsed time while running)
 * with the full localized timestamp on hover (#226).
 *
 * Keyboard & a11y: always exposes `dateTime` ISO attribute and full localized `title`.
 */
export function RelativeTime({
  at,
  now = Date.now(),
  elapsed = false,
  className,
}: {
  at: string;
  now?: number;
  elapsed?: boolean;
  className?: string;
}) {
  const { i18n } = useTranslation();
  const timestamp = Date.parse(at);
  if (!Number.isFinite(timestamp)) return null;
  const full = new Date(timestamp).toLocaleString(i18n.language);
  const text = elapsed ? formatElapsedTime(at, now) : formatRelativeTime(i18n.language, at, now);
  return (
    <time className={className ? `ui-relative-time ${className}` : "ui-relative-time"} dateTime={at} title={full}>
      {text}
    </time>
  );
}
