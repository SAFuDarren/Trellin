import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import i18n, { setLanguage } from "../i18n";
import en from "../i18n/en.json";
import zh from "../i18n/zh-CN.json";
import { errorText, guidanceBlockerText } from "./errorText";

afterEach(async () => {
  vi.unstubAllGlobals();
  await setLanguage("en");
});

it("explains an unreadable reply in either language without exposing the response", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response("<html>unexpected response</html>")),
  );
  const failure: unknown = await api("fixture", "/api/claims").catch((error: unknown) => error);
  expect(failure).toBeInstanceOf(ApiError);
  expect(errorText(i18n.t, failure, "requestErrors.claims")).toBe(en.errors.unreadable_response);
  await setLanguage("zh-CN");
  expect(errorText(i18n.t, failure, "requestErrors.claims")).toBe(zh.errors.unreadable_response);
});

it("prefers a known code and distinguishes denied access from a missing session", () => {
  const explain = (error: ApiError) => errorText(i18n.t, error, "requestErrors.review");
  expect(explain(new ApiError(403, "details", "review.identity_required"))).toBe(en.errors["review.identity_required"]);
  expect(explain(new ApiError(403, "Forbidden."))).toBe(en.requestErrors.forbidden);
  expect(explain(new ApiError(401, "details"))).toBe(en.errors["request.unauthenticated"]);
  expect(explain(new ApiError(403, "Open the workbench using the session link from its launcher."))).toBe(
    en.errors["request.unauthenticated"],
  );
  expect(explain(new ApiError(409, "project_canvas.invalid"))).toBe(en.errors["project_canvas.invalid"]);
});

it("uses the current action's fallback for unknown codes, raw messages and unexpected exceptions", async () => {
  await setLanguage("zh-CN");
  for (const failure of [
    new ApiError(500, "raw error", "internal.unknown"),
    new ApiError(500, "raw error"),
    new ApiError(500, "request_failed"),
    new ApiError(500, "intakeReview"),
    new Error("unexpected exception"),
    "internal.unknown",
    { message: "raw error" },
  ]) {
    expect(errorText(i18n.t, failure, "requestErrors.review")).toBe(zh.requestErrors.review);
    expect(errorText(i18n.t, failure, "requestErrors.inbox")).toBe(zh.requestErrors.inbox);
  }
});

it("preserves proof-note restrictions and ignores unrecognized blocker details", async () => {
  await setLanguage("zh-CN");
  const explain = (message: string) => errorText(i18n.t, new ApiError(409, message), "requestErrors.note");
  expect(explain("Enter 1 to 1500 characters.")).toBe(zh.requestErrors.noteLength);
  expect(explain("Sending this note to Codex needs an explicit confirmation.")).toBe(zh.requestErrors.noteConfirmation);
  const guidance = { guidance_reason: "This proof scope includes material that has not been released to Codex." };
  expect(guidanceBlockerText(i18n.t, guidance, zh.composer.viewOnly)).toBe(zh.composer.blockers.public_basis);
  const unknown = { guidance_blocker: "future_blocker", guidance_reason: "raw diagnostics" };
  expect(guidanceBlockerText(i18n.t, unknown, zh.composer.viewOnly)).toBe(zh.composer.viewOnly);
});

it("maps a known intake restriction without disclosing a new internal key", () => {
  const explain = (code: string) => errorText(i18n.t, new ApiError(409, code), "errors.intakeReview.unavailable");
  expect(explain("intakeReview.stale")).toBe(en.errors.intakeReview.stale);
  expect(explain("intakeReview.private_code")).toBe(en.errors.intakeReview.unavailable);
});
