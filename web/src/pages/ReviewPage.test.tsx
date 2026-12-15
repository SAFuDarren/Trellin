import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, assert, expect, it, vi } from "vitest";
import i18n from "i18next";
import type { InboxItem } from "../api/sections";
import "../i18n";
import en from "../i18n/en.json";
import { reviewItemHref, reviewOptions } from "../shell/reviewItems";
import { openInDestinationLabel } from "../shell/spaces";
import { OtherItem } from "./ReviewPage";

const claimId = "20000000-0000-4000-8000-000000000001";
const runId = "20000000-0000-4000-8000-000000000002";
const digest = "a".repeat(64);
const item: InboxItem = {
  kind: "checker_hold",
  item_id: "20000000-0000-4000-8000-000000000003",
  claim_id: claimId,
  claim_title: "Sum of two even numbers",
  waiting_since: "2026-11-01T12:10:01Z",
  question: "Review the change to this checker.",
  detail: { run_id: runId, revision: 2, sha256: digest },
  priority: 1,
};

afterEach(cleanup);

it("shows the review question and workbench action before the audit payload", () => {
  const onOpen = vi.fn();
  render(<OtherItem item={item} onOpen={onOpen} />);

  expect(screen.getByRole("heading", { name: en.review.kinds.checker_hold })).toBeTruthy();
  expect(screen.getByText(item.claim_title!)).toBeTruthy();
  expect(screen.getByText(item.question)).toBeTruthy();
  expect(screen.getByText(runId).closest("details")?.open).toBe(false);
  expect(screen.queryByText(digest)).toBeNull();

  fireEvent.click(screen.getByText(en.common.technicalDetails));
  expect(screen.getByText(runId).closest("details")?.open).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: openInDestinationLabel(i18n.getFixedT("en"), "map") }));
  expect(onOpen).toHaveBeenCalledWith(claimId);
});

it.each(["en", "zh-CN"])("opens the exact conjecture review in %s", async (language) => {
  const goal = { ...item, kind: "choose_conjecture", claim_id: null, claim_title: null };
  const onOpen = vi.fn();
  const original = i18n.language;
  await i18n.changeLanguage(language);
  try {
    const t = i18n.getFixedT(language);
    render(<OtherItem item={goal} onOpen={onOpen} />);
    const link = screen.getByRole("link", { name: t("agentWork.openReview") });
    expect(link.getAttribute("href")).toBe(reviewItemHref(goal));
    expect(screen.queryByText(t("review.notInApp"))).toBeNull();
    expect(onOpen).not.toHaveBeenCalled();
  } finally {
    cleanup();
    await i18n.changeLanguage(original);
  }
});

it("distinguishes reviews submitted at the same time without showing identifiers", () => {
  const next = { ...item, item_id: "20000000-0000-4000-8000-000000000004" };
  const [first, second] = reviewOptions(i18n.getFixedT("en"), "en", [item, next]);
  assert(first && second);

  expect(first.label).toBe(en.review.kinds.checker_hold);
  expect(first.detail).not.toContain(digest.slice(0, 12));
  expect(first.detail).not.toContain(item.item_id.slice(0, 12));
  expect(second.detail).not.toBe(first.detail);
  expect([first.href, second.href]).toEqual([reviewItemHref(item), reviewItemHref(next)]);
});
