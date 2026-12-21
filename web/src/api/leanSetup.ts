import { api } from "./client";
import type { LeanSetupStatus } from "./claims.generated";

export type { LeanSetupStatus } from "./claims.generated";
export type LeanSetupState = LeanSetupStatus["state"];

export type LeanErrorCode =
  | "missing_toolchain"
  | "timeout"
  | "missing_import"
  | "unknown_identifier"
  | "type_mismatch"
  | "unsolved_goals"
  | "syntax_error"
  | "unknown";

export type LeanErrorTranslation = {
  code: LeanErrorCode;
  detail: string | null;
  raw_log: string;
};

export type LeanPrepareResult = LeanSetupStatus & {
  prepared: boolean;
  mathlib_fetched: boolean;
  error?: LeanErrorTranslation;
};

export function fetchLeanSetup(session: string, signal?: AbortSignal): Promise<LeanSetupStatus> {
  return api<LeanSetupStatus>(session, "/api/lean-setup", { signal });
}

export function prepareLeanSetup(
  session: string,
  options: { fetch_mathlib?: boolean } = {},
): Promise<LeanPrepareResult> {
  return api<LeanPrepareResult>(session, "/api/lean-setup/prepare", {
    data: options.fetch_mathlib ? { fetch_mathlib: true } : {},
  });
}
