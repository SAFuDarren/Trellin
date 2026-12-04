import { api } from "./client";

export type LeanSetupState =
  | "ready"
  | "needs_prepare"
  | "missing_toolchain"
  | "missing_mathlib"
  | "unsupported_platform";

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

export type LeanSetupStatus = {
  state: LeanSetupState;
  toolchain: string;
  platform_supported: boolean;
  project_prepared: boolean;
  toolchain_installed: boolean;
  toolchain_default: boolean;
  mathlib_ready: boolean;
  lean_core_ready: boolean;
  can_prepare: boolean;
  can_fetch_mathlib: boolean;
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
