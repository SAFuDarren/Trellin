import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import { LeanStatementBlock } from "./LeanStatementBlock";

afterEach(cleanup);

describe("LeanStatementBlock", () => {
  it("renders unwrapped statements directly without extra controls", () => {
    const raw = "∀ n : Nat, n = 0 + n";
    const { container } = render(<LeanStatementBlock text={raw} className="lean" />);
    const pre = container.querySelector("pre.lean");
    expect(pre?.textContent).toBe(raw);
    expect(screen.queryByText("Show exact text")).toBeNull();
    expect(screen.queryByRole("button", { name: "Copy exact text" })).toBeNull();
  });

  it("renders checker-wrapped statements readably while keeping byte-exact text reachable and copyable", async () => {
    const raw = "∀ (a : Nat) (b : Nat), (\na = b\n) → (\nb = a\n)";
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const { container } = render(<LeanStatementBlock text={raw} className="lean" />);
    const readable = container.querySelector(".lean-statement-block > pre.lean");
    expect(readable?.textContent).toBe("∀ (a : Nat) (b : Nat),\n  a = b →\n  b = a");

    // Exact stored text is reachable in the fold and matches byte for byte.
    const summary = screen.getByText("Show exact text");
    fireEvent.click(summary);
    const exactPre = container.querySelector(".lean-statement-exact > pre.lean");
    expect(exactPre?.textContent).toBe(raw);

    // Clicking Copy exact text writes the byte-exact raw string to clipboard.
    fireEvent.click(screen.getByRole("button", { name: "Copy exact text" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(raw));
    expect(await screen.findByRole("button", { name: "Copied exact text" })).toBeTruthy();
  });
});
