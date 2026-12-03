import { expect, test, type Page } from "@playwright/test";
import type { Squad } from "../src/api/teamSquads";
import { mockSquadReads, sampleSquad, squadAgents } from "./squad-fixture";

async function openSquads(page: Page, locale = "en") {
  await page.goto("/#session=fixture");
  await page
    .locator("nav.rail")
    .getByRole("link", { name: locale === "en" ? /^Team/ : /^团队/ })
    .click();
  const link = page
    .locator(".section-nav")
    .getByRole("link", { name: locale === "en" ? "Squads" : "小队", exact: true });
  await link.click();
  await expect(link).toHaveAttribute("aria-current", "page");
}

test("a named Squad keeps its bindings and revision across a retry, a conflict, and reopening", async ({ page }) => {
  let current: Squad | undefined;
  const saves: Squad[] = [];
  const otherRequests: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/squad-runs") || (request.method() === "POST" && path !== "/api/team-squads/save")) {
      otherRequests.push(path);
    }
  });
  await mockSquadReads(page, () => (current ? [current] : []));
  await page.route("**/api/team-squads/save", (route) => {
    const request = route.request();
    expect(request.method()).toBe("POST");
    expect(request.headers()["x-rm-session"]).toBe("fixture");
    const draft = request.postDataJSON() as Squad;
    saves.push(draft);
    if (!current) {
      current = { ...draft, revision: 1 };
      return route.fulfill({ status: 503, json: { error: "unreadable_response" } });
    }
    if (draft.revision === 0 && draft.id === current.id && draft.name === current.name) {
      return route.fulfill({ json: { squad: current } });
    }
    if (draft.revision !== current.revision) {
      return route.fulfill({ status: 409, json: { error: "team_squads.conflict" } });
    }
    current = { ...draft, revision: current.revision + 1 };
    return route.fulfill({ json: { squad: current } });
  });

  await openSquads(page);
  await expect(page.getByText("No Squads saved for this project.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Add Squad" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("Execute and review (version 1)", { exact: true }).click();
  await expect(dialog.getByRole("listitem")).toHaveCount(5);
  await expect(dialog.getByText("Up to 1 round of rework.", { exact: true })).toBeVisible();
  const name = dialog.getByRole("textbox", { name: "Squad name" });
  const executor = dialog.getByRole("combobox", { name: "Executor" });
  const reviewer = dialog.getByRole("combobox", { name: "Reviewer" });
  const save = dialog.getByRole("button", { name: "Save Squad" });
  await name.fill(" Proof readers ");
  await executor.selectOption(squadAgents[0]!.id);
  await reviewer.selectOption(squadAgents[0]!.id);
  await expect(dialog.getByRole("alert")).toHaveText("Choose different Agents for executor and reviewer.");
  await save.click();
  expect(saves).toHaveLength(0);
  await reviewer.selectOption(squadAgents[1]!.id);
  await save.click();
  await expect(dialog.getByRole("alert")).toHaveText("Could not save the Squad. Your draft is still here. Try again.");
  await expect(name).toHaveValue(" Proof readers ");
  await save.click();
  await expect(dialog).toBeHidden();
  const first = saves[0]!;
  expect(first.id).toMatch(/^[a-f0-9-]{36}$/);
  expect(first).toEqual({ ...sampleSquad, id: first.id, revision: 0 });
  expect(saves).toEqual([first, first]);
  const row = page.getByRole("row", { name: /Proof readers/ });
  await expect(row).toContainText("Methods Agent");
  await expect(row).toContainText("Review Agent");

  await row.getByRole("button", { name: "Edit Squad Proof readers" }).click();
  await expect(executor).toHaveValue(squadAgents[0]!.id);
  await expect(reviewer).toHaveValue(squadAgents[1]!.id);
  current = {
    ...first,
    revision: 2,
    name: "Updated elsewhere",
    executor_id: squadAgents[1]!.id,
    reviewer_id: squadAgents[0]!.id,
  };
  await name.fill("Stale edit");
  await save.click();
  await expect(dialog.getByRole("alert")).toContainText("This Squad changed after you opened it.");
  await expect(name).toHaveValue("Stale edit");
  await expect(save).toBeDisabled();
  expect(saves[2]).toEqual({ ...first, name: "Stale edit", revision: 1 });
  await dialog.getByRole("button", { name: "Replace draft with latest saved version" }).click();
  await expect(name).toHaveValue("Updated elsewhere");
  await expect(reviewer).toHaveValue(squadAgents[0]!.id);
  await name.fill("Updated Squad");
  await save.click();
  await expect(dialog).toBeHidden();
  expect(saves[3]).toEqual({ ...current, revision: 2 });

  await page.reload();
  await page.getByRole("button", { name: "Edit Squad Updated Squad" }).click();
  await expect(reviewer).toHaveValue(squadAgents[0]!.id);
  await expect(executor).toHaveValue(squadAgents[1]!.id);
  expect(saves).toHaveLength(4);
  expect(otherRequests).toEqual([]);
});

test("missing and unavailable Squad bindings remain actionable in a compact Chinese window", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
  const current = { ...sampleSquad, reviewer_id: "88888888-8888-4888-8888-888888888888" };
  await mockSquadReads(page, () => [current]);
  await openSquads(page, "zh-CN");
  await page.getByRole("button", { name: "编辑小队 Proof readers" }).click();
  const dialog = page.getByRole("dialog", { name: "编辑小队" });
  await expect(dialog.getByRole("alert")).toHaveText("当前项目已无法使用这位审阅者，请另选一位。");
  const reviewer = dialog.getByRole("combobox", { name: "审阅者" });
  await expect(reviewer).toHaveValue(current.reviewer_id);
  await expect(reviewer.getByRole("option", { name: "Offline Agent（连接不可用）" })).toHaveAttribute("disabled", "");
  await reviewer.selectOption(squadAgents[1]!.id);
  await expect(dialog.getByRole("alert")).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "保存小队" })).toBeInViewport();
  expect(await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
});
