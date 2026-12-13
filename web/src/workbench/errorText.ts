import type { TFunction } from "i18next";
import { ApiError } from "../api/client";
import en from "../i18n/en.json";

const knownCodes = new Set([
  ...Object.entries(en.errors)
    .filter(([, message]) => typeof message === "string")
    .map(([code]) => code),
  ...Object.keys(en.errors.intakeReview).map((code) => `intakeReview.${code}`),
]);

// Older workbench routes send fixed English messages instead of error codes.
// Recognize the actionable ones without treating arbitrary responses as UI text.
const legacyBlockers = new Map([
  ["Notes need database version 0070 to be enabled.", "composer.blockers.schema"],
  ["Notes to Codex need database version 0071 to be enabled.", "composer.blockers.codex_schema"],
  ["Update this workspace’s database to use proof notes with a Team connection.", "composer.blockers.connected_schema"],
  ["Confirm the Lean statement and its basis for this claim first.", "composer.blockers.scope"],
  ["This proof scope includes material that has not been released to Codex.", "composer.blockers.public_basis"],
]);

const legacyErrors = new Map([
  ...legacyBlockers,
  ["Open the workbench using the session link from its launcher.", "errors.request.unauthenticated"],
  ["This project database needs the workbench schema. See the workbench guide.", "requestErrors.upgrade"],
  ["Could not read the selected research database.", "errors.database.unavailable"],
  ["Supply the evidence, approve or return, your name and a reason.", "review.needNameAndReason"],
  ["Bind the workspace to its database to resolve a local user.", "errors.review.identity_required"],
  ["The requested review record is unavailable in this workspace.", "errors.review.not_found"],
  ["The evidence is no longer eligible for this review.", "errors.review.not_pending"],
  ["The record has changed; refresh and try again.", "requestErrors.changed"],
  ["Choose a node on the graph.", "composer.chooseNode"],
  ["Choose who should receive the note.", "chat.guidanceUnavailable"],
  ["Enter 1 to 1500 characters.", "requestErrors.noteLength"],
  ["Sending this note to Codex needs an explicit confirmation.", "requestErrors.noteConfirmation"],
  ["This request was already used for another note; send a new one.", "requestErrors.noteConflict"],
  ["The Lean statement is unconfirmed or has changed; refresh and try again.", "composer.blockers.scope"],
  ["This claim does not accept notes on this channel.", "chat.guidanceUnavailable"],
  ["This node has changed; refresh the claim first.", "requestErrors.changed"],
]);

export function guidanceBlockerText(
  t: TFunction,
  activity: { guidance_blocker?: string | null; guidance_reason?: string },
  fallback: string,
) {
  const blocker = activity.guidance_blocker;
  if (blocker && Object.hasOwn(en.composer.blockers, blocker)) return t(`composer.blockers.${blocker}`);
  const key = legacyBlockers.get(activity.guidance_reason ?? "");
  return key ? t(key) : fallback;
}

/** Only catalogued errors can override the explanation for the current operation. */
export function errorText(t: TFunction, error: unknown, fallbackKey: string): string {
  if (!(error instanceof ApiError)) return t(fallbackKey);
  const code = error.code ?? error.message;
  if (code === "claim_activity.mismatch") return t("chat.mismatch");
  if (code !== "request_failed" && knownCodes.has(code)) return t(`errors.${code}`);
  if (!error.code) {
    const key = legacyErrors.get(error.message);
    if (key) return t(key);
  }
  if (error.status === 401) return t("errors.request.unauthenticated");
  if (error.status === 403) return t("requestErrors.forbidden");
  return t(fallbackKey);
}
