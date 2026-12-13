import type { TFunction } from "i18next";
import type { InboxItem } from "../api/sections";
import { timeText } from "../workbench/text";
import { squadRunHref } from "./route";
import { destinationHref } from "./spaces";

export const GOAL_REVIEW_ROUTE = "goal:";

export function reviewItemHref(item: Pick<InboxItem, "item_id" | "kind">) {
  if (item.kind === "review_squad_run") return squadRunHref(item.item_id);
  return destinationHref("review", (item.kind === "choose_conjecture" ? GOAL_REVIEW_ROUTE : "") + item.item_id);
}

export function reviewItemKindLabel(t: TFunction, item: InboxItem): string {
  if (item.kind === "review_evidence" && item.detail?.kind === "counterexample")
    return t("review.kinds.counterexample");
  return t(`review.kinds.${item.kind}`, { defaultValue: item.kind.replace(/_/g, " ") });
}

export function reviewResultName(item: InboxItem): string | undefined {
  if (item.kind !== "review_evidence") return;
  const title = item.detail?.title;
  if (typeof title === "string" && title.trim()) return title.trim();
  const declaration = item.detail?.declaration;
  if (typeof declaration === "string") return declaration.trim().split(".").pop() || undefined;
}

export function isReviewItem(item: Pick<InboxItem, "kind">) {
  return item.kind.startsWith("review_") || item.kind === "checker_hold";
}

export function reviewLinkLabel(t: TFunction, items: readonly InboxItem[]) {
  return t(
    items.every((item) => item.kind === "review_evidence")
      ? "claimProgress.resultsToReview"
      : "claimProgress.itemsToReview",
    { count: items.length },
  );
}

export function reviewOptions(t: TFunction, language: string, items: readonly InboxItem[]) {
  const occurrences = new Map<string, number>();
  const number = new Intl.NumberFormat(language);
  return items.map((item) => {
    const label = reviewResultName(item) || reviewItemKindLabel(t, item);
    const submitted = timeText(language, item.waiting_since, true);
    const key = JSON.stringify([label, submitted]);
    const occurrence = (occurrences.get(key) ?? 0) + 1;
    occurrences.set(key, occurrence);
    return {
      id: item.kind + ":" + item.item_id,
      label,
      detail: [submitted, occurrence > 1 ? number.format(occurrence) : ""].filter(Boolean).join(" · "),
      href: reviewItemHref(item),
    };
  });
}
