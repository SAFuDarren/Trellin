import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { LeanErrorBanner } from "./LeanErrorBanner";
import { LeanSetupCard } from "./LeanSetupCard";

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  await i18n.changeLanguage("en");
});

it("does not probe or download Lean automatically on mount and prepares on click", async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (path === "/api/lean-setup" && (!init?.method || init.method === "GET")) {
      return Response.json({
        state: "needs_prepare",
        toolchain: "leanprover/lean4:v4.19.0",
        platform_supported: true,
        project_prepared: false,
        toolchain_installed: true,
        toolchain_default: true,
        mathlib_ready: false,
        lean_core_ready: false,
        can_prepare: true,
        can_fetch_mathlib: false,
      });
    }
    if (path === "/api/lean-setup/prepare" && init?.method === "POST") {
      return Response.json({
        state: "missing_mathlib",
        toolchain: "leanprover/lean4:v4.19.0",
        platform_supported: true,
        project_prepared: true,
        toolchain_installed: true,
        toolchain_default: true,
        mathlib_ready: false,
        lean_core_ready: true,
        can_prepare: false,
        can_fetch_mathlib: true,
        prepared: true,
        mathlib_fetched: false,
      });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<LeanSetupCard session="test-session" />);
  expect(fetchMock).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Check Lean environment" }));
  expect(await screen.findByText("Workspace Lean project not prepared yet")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Prepare Lean environment" }));
  expect(await screen.findByText("Lean Core ready · Mathlib cache not downloaded")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Download Mathlib cache" })).toBeTruthy();
});

it("offers installation commands only on request when Lean is missing", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ state: "missing_toolchain", toolchain: "leanprover/lean4:v4.19.0" })),
  );
  render(<LeanSetupCard session="test-session" />);
  fireEvent.click(screen.getByRole("button", { name: "Check Lean environment" }));
  expect(await screen.findByText("Lean 4.19.0 is missing")).toBeTruthy();
  const help = screen.getByText("elan toolchain install leanprover/lean4:v4.19.0").closest("details");
  expect(help?.open).toBe(false);
  fireEvent.click(screen.getByText("Install Lean using Terminal"));
  expect(help?.open).toBe(true);
});

it("renders readable localized Lean errors with raw compiler log collapsed inside TechnicalDetails", async () => {
  const raw = "foo.lean:14:2: error: unknown identifier 'MissingLemma'";
  render(<LeanErrorBanner rawLog={raw} />);

  expect(screen.getByText("Lean could not find a referenced lemma or symbol.")).toBeTruthy();
  expect(screen.getByText("MissingLemma")).toBeTruthy();
  const details = screen.getByText("Raw compiler log").closest("details");
  expect(details?.open).toBe(false);
  expect(screen.getByText(raw)).toBeTruthy();

  await i18n.changeLanguage("zh-CN");
  expect(await screen.findByText("Lean 找不到引用的引理或标识符。")).toBeTruthy();
});
