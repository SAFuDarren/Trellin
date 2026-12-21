// SPDX-License-Identifier: Apache-2.0
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import en from "../i18n/en.json";
import { ActionFeedback } from "./ActionFeedback";

afterEach(cleanup);

describe("ActionFeedback", () => {
  it("renders status/alert semantics and data-tone attributes for info, success, and error toasts", () => {
    const onDismiss = vi.fn();
    const { rerender } = render(<ActionFeedback message="Link removed." onDismiss={onDismiss} />);
    const info = screen.getByRole("status");
    expect(info.getAttribute("data-tone")).toBe("info");
    expect(info.textContent).toContain("Link removed.");

    rerender(<ActionFeedback tone="success" message="Theorem added." onDismiss={onDismiss} />);
    const success = screen.getByRole("status");
    expect(success.getAttribute("data-tone")).toBe("success");

    const onRetry = vi.fn();
    rerender(
      <ActionFeedback
        tone="error"
        message="Could not save layout."
        action={{ label: "Retry", disabled: false, run: onRetry }}
        onDismiss={onDismiss}
      />,
    );
    const error = screen.getByRole("status");
    expect(error.getAttribute("data-tone")).toBe("error");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: en.graphActions.dismiss }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});
