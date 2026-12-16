// SPDX-License-Identifier: Apache-2.0
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import en from "../i18n/en.json";
import { LoadError, LoadingRegion, PlaceholderBar, SLOW_LOADING_MS } from "./LoadingState";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("LoadingState primitives", () => {
  it("sets aria-busy, renders decorative placeholders as aria-hidden, and reveals a single status message once when slow", () => {
    vi.useFakeTimers();
    const { container } = render(
      <LoadingRegion label={en.notice.loadingClaim}>
        <PlaceholderBar variant="title" width="70%" />
        <PlaceholderBar variant="code" width="100%" />
      </LoadingRegion>,
    );

    const region = container.querySelector('[data-loading-region="true"]');
    expect(region?.getAttribute("aria-busy")).toBe("true");
    expect(region?.getAttribute("data-slow")).toBeNull();
    const blocks = container.querySelectorAll(".loading-block");
    expect(blocks.length).toBe(2);
    for (const block of blocks) expect(block.getAttribute("aria-hidden")).toBe("true");

    // Initially one sr-only status element, no visible text-only loading message.
    const statusesBefore = screen.getAllByRole("status");
    expect(statusesBefore).toHaveLength(1);
    expect(statusesBefore[0]!.textContent).toBe(en.notice.loadingClaim);
    expect(statusesBefore[0]!.className).toContain("sr-only");

    // Advance past slow threshold: still the same single status node, now visibly reassuring.
    act(() => {
      vi.advanceTimersByTime(SLOW_LOADING_MS);
    });
    expect(region?.getAttribute("data-slow")).toBe("true");
    const statusesAfter = screen.getAllByRole("status");
    expect(statusesAfter).toHaveLength(1);
    expect(statusesAfter[0]).toBe(statusesBefore[0]);
    expect(statusesAfter[0]!.textContent).toBe(en.common.stillWorking);
    expect(statusesAfter[0]!.className).toContain("loading-slow-note");

    // Advancing further never adds or changes status announcements.
    act(() => {
      vi.advanceTimersByTime(SLOW_LOADING_MS * 5);
    });
    expect(screen.getAllByRole("status")).toHaveLength(1);
    expect(screen.getByRole("status").textContent).toBe(en.common.stillWorking);
  });

  it("supports list semantics (as='ol') and suppressed secondary announcements", () => {
    vi.useFakeTimers();
    const { container } = render(
      <LoadingRegion as="ol" announce={false} ariaLabel={en.chat.feed}>
        <li aria-hidden="true">
          <PlaceholderBar width="60%" />
        </li>
      </LoadingRegion>,
    );

    const list = container.querySelector("ol");
    expect(list?.getAttribute("aria-busy")).toBe("true");
    expect(screen.queryAllByRole("status")).toHaveLength(0);

    act(() => {
      vi.advanceTimersByTime(SLOW_LOADING_MS);
    });
    expect(screen.queryAllByRole("status")).toHaveLength(0);
    expect(container.querySelector("li.loading-slow-note")?.textContent).toBe(en.common.stillWorking);
  });

  it("renders LoadError with an alert message and working Retry button", () => {
    const onRetry = vi.fn();
    const { rerender } = render(<LoadError message="Request failed" onRetry={onRetry} />);

    expect(screen.getByRole("alert").textContent).toBe("Request failed");
    const retry = screen.getByRole<HTMLButtonElement>("button", { name: en.common.retry });
    expect(retry.disabled).toBe(false);
    fireEvent.click(retry);
    expect(onRetry).toHaveBeenCalledTimes(1);

    rerender(<LoadError message="Request failed" onRetry={onRetry} retrying />);
    const busyRetry = screen.getByRole<HTMLButtonElement>("button", { name: en.common.loading });
    expect(busyRetry.disabled).toBe(true);
    expect(busyRetry.getAttribute("aria-busy")).toBe("true");
  });
});
