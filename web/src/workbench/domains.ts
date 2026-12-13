import type { TFunction } from "i18next";

// Only built-in codes are translation keys. A project can supply an arbitrary domain name.
const known = new Set([
  "lean-core",
  "flow",
  "fixed-directed-max-flow",
  "graph-coloring",
  "linear-program",
  "semidefinite-program",
]);

export function domainName(t: TFunction, code: string | null | undefined) {
  if (!code) return t("sidebar.uncategorized");
  return known.has(code) ? t(`domainNames.${code}`) : code;
}

// Older bookmarks used the translated label as the URL value. A literal custom code takes precedence.
export function domainFilter(sub: string, codes: readonly string[]): string | null {
  if (!sub.startsWith("domain:")) return null;
  const code = sub.slice(7);
  if ((code === "Uncategorized" || code === "未分类") && codes.includes("") && !codes.includes(code)) return "";
  return code;
}

// Pickers search their visible detail and this extra text. Keep raw codes out of the accessible description.
export function domainOption(t: TFunction, code: string | null | undefined) {
  return { detail: code ? domainName(t, code) : undefined, searchText: code ?? undefined };
}
