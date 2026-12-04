import type { LeanErrorCode, LeanErrorTranslation } from "../api/leanSetup";

const MAX_RAW_CHARS = 8000;
const MAX_DETAIL_CHARS = 160;

const PATTERNS: ReadonlyArray<readonly [LeanErrorCode, RegExp]> = [
  [
    "missing_toolchain",
    /(?:neither elan nor lean|no default toolchain|toolchain\s+\S+\s+is not installed|elan:.*not found|lean:.*not found|lake:.*not found|command not found.*(?:lean|lake|elan))/i,
  ],
  [
    "timeout",
    /(?:deterministic\s+timeout|maximum\s+recursion\s+depth|exceeded.*heartbeats|timed?\s*out|timeout\s+expired)/i,
  ],
  [
    "missing_import",
    /(?:unknown\s+(?:package|module\s+prefix)|object\s+file\s+.*of\s+module\s+.*does\s+not\s+exist|invalid\s+import|failed\s+to\s+read\s+.*Mathlib|no\s+such\s+file\s+or\s+directory.*Mathlib)/i,
  ],
  ["unknown_identifier", /unknown\s+(?:identifier|constant)\s+['‘`]?([^\s'’`\n:]+)['’`]?/i],
  ["type_mismatch", /(?:application\s+type\s+mismatch|type\s+mismatch|failed\s+to\s+synthesize)/i],
  ["unsolved_goals", /(?:unsolved\s+goals|declaration\s+uses\s+'sorry')/i],
  ["syntax_error", /(?:expected\s+token|unexpected\s+token|unexpected\s+end\s+of\s+input|invalid\s+syntax)/i],
];

function trim(text: string, limit: number): string {
  const cleaned = text.trim();
  if (cleaned.length <= limit) return cleaned;
  return `${cleaned.slice(0, limit - 1).trimEnd()}…`;
}

export function translateLeanError(rawLog: string): LeanErrorTranslation {
  const normalized = trim(rawLog, MAX_RAW_CHARS);
  if (!normalized) return { code: "unknown", detail: null, raw_log: "" };
  for (const [code, pattern] of PATTERNS) {
    const match = pattern.exec(normalized);
    if (!match) continue;
    let detail: string | null = null;
    if (match[1]) {
      detail = trim(match[1], MAX_DETAIL_CHARS) || null;
    } else if (code === "missing_import" || code === "type_mismatch" || code === "syntax_error") {
      const line = normalized.split(/\r?\n/).find((entry) => pattern.test(entry)) ?? "";
      detail = trim(line, MAX_DETAIL_CHARS) || null;
    }
    return { code, detail, raw_log: normalized };
  }
  return { code: "unknown", detail: null, raw_log: normalized };
}

export function looksLikeLeanDiagnostic(text: string): boolean {
  return translateLeanError(text).code !== "unknown";
}
