import { expect, test, type Page } from "@playwright/test";
import { FIXTURE_CLAIM_TITLE, openProof } from "./project-map";
import { mockWorkspaceEvents } from "./workspace-events";

const claim = "11111111-1111-4111-8111-111111111111";
const nodeId = "obligation:55555555-5555-4555-8555-555555555555:2";
const workspace = "aaaa0000-0000-4000-8000-000000000001";
const revision = "92345678-1234-4567-8123-123456789abc";
const text = "Check both boundary cases of the recorded implication.";
const locator = { claim_id: claim, node_id: nodeId, revision };
const pin = {
  ...locator,
  claim_title: FIXTURE_CLAIM_TITLE,
  node_title: "Proof obligation 2",
  status: "current",
};

async function openPinnedNote(page: Page, chinese = false) {
  await page.getByRole("button", { name: chinese ? "浏览已固定笔记" : "Browse pinned notes" }).press("Enter");
  await expect(page.getByRole("option", { name: chinese ? /^打开「/ : /^Open pinned note for / })).toBeVisible();
  await page.getByRole("combobox", { name: chinese ? "搜索已固定笔记" : "Search pinned notes" }).press("Enter");
}

test("keeps an exact private note on the compact project map across sessions", async ({ page }) => {
  await page.setViewportSize({ width: 920, height: 640 });
  const newerText = "A newer note for the same obligation.";
  const changes: unknown[] = [];
  const noteReads: string[] = [];
  const sideEffects: string[] = [];
  let pinned = false;
  let visible = false;
  let stale = false;

  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (
      request.method() === "POST" &&
      /^\/api\/(guidance|agent-work|squad-runs|conversations|project-canvas|proof-drafts)(?:\/|$)/.test(path)
    ) {
      sideEffects.push(path);
    }
  });

  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), review_identity: { workspace_id: workspace } },
    });
  });
  await page.route(/\/api\/activity\?claim=/, async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), guidance_channels: [], proof_draft_available: true },
    });
  });
  await page.route(/\/api\/proof-drafts\?/, (route) => {
    const query = new URL(route.request().url()).searchParams;
    expect(query.get("claim_id")).toBe(claim);
    const draft =
      query.get("node_id") === nodeId
        ? {
            revision: stale ? "92345678-1234-4567-8123-123456789abd" : revision,
            text: stale ? newerText : text,
            updated_at: "2026-11-25T09:00:00Z",
          }
        : null;
    return route.fulfill({ json: { draft } });
  });
  await page.route("**/api/proof-note-pins", (route) => {
    if (route.request().method() === "POST") {
      const action = route.request().postDataJSON();
      changes.push(action);
      if (action.action === "visibility") {
        expect(typeof action.visible).toBe("boolean");
        visible = action.visible;
      } else {
        expect(action).toEqual({ action: pinned ? "unpin" : "pin", ...locator });
        pinned = !pinned;
      }
    }
    return route.fulfill({ json: { available: true, visible, pins: pinned ? [pin] : [] } });
  });
  await page.route(/\/api\/proof-note-pins\/note\?/, (route) => {
    const query = Object.fromEntries(new URL(route.request().url()).searchParams);
    expect(query).toEqual(locator);
    noteReads.push(route.request().headers()["x-rm-session"]!);
    return stale
      ? route.fulfill({ status: 409, json: { error: "proof_note_pins.stale" } })
      : route.fulfill({ json: { note: { ...pin, text } } });
  });

  await page.goto("/#session=fixture");
  await openProof(page);
  await page
    .locator(".main-proof-graph")
    .getByRole("button", { name: /^Proof obligation 2\b/ })
    .click();
  const activity = page.locator("details.inspector-activity");
  if ((await activity.getAttribute("open")) === null) await activity.locator(":scope > summary").click();
  await expect(page.getByRole("textbox", { name: "Proof opinion" })).toHaveValue(text);
  await page.getByRole("button", { name: "Pin note", exact: true }).press("Enter");
  await expect(page.getByText("Note pinned", { exact: true })).toBeVisible();
  await page.locator(".proof-return").click();
  const mapCard = page.locator(`.project-canvas-plot button[data-claim-id="${claim}"]`);
  await expect(mapCard).toBeFocused();

  const layer = page.getByRole("region", { name: "Pinned private notes" });
  const browse = layer.getByRole("button", { name: "Browse pinned notes" });
  await layer.getByRole("button", { name: "Show pinned notes" }).press("Enter");
  await expect(browse).toBeVisible();
  await expect(mapCard).toHaveAttribute("data-pinned-note-count", "1");
  await layer.getByRole("button", { name: "Hide pinned notes" }).press("Enter");
  await expect(browse).toBeHidden();
  await expect(mapCard).not.toHaveAttribute("data-pinned-note-count", "1");

  await page.goto("/?reopen#session=fixture-rotated");
  await expect(browse).toBeHidden();
  await expect(mapCard).not.toHaveAttribute("data-pinned-note-count", "1");
  await layer.getByRole("button", { name: "Show pinned notes" }).press("Enter");
  await openPinnedNote(page);
  const note = page.getByRole("dialog", { name: "Pinned note", exact: true });
  await expect(note).toContainText(text);
  expect(noteReads).toEqual(["fixture-rotated"]);
  await note.getByRole("button", { name: "View proof node" }).press("Enter");
  const location = page.getByRole("navigation", { name: "Current location" });
  await expect(location.locator('[aria-current="page"]')).toHaveText("Proof obligation 2");
  await page.locator(".proof-return").click();
  await expect(mapCard).toBeFocused();

  stale = true;
  await openPinnedNote(page);
  await expect(note).toContainText("This saved note version is no longer current.");
  await expect(note).not.toContainText(newerText);
  await expect(note).not.toContainText(text);
  await note.getByRole("button", { name: "Remove pin" }).press("Enter");
  await expect(note).toBeHidden();
  await expect(mapCard).not.toHaveAttribute("data-pinned-note-count", "1");
  expect(changes).toEqual([
    { action: "pin", ...locator },
    { action: "visibility", visible: true },
    { action: "visibility", visible: false },
    { action: "visibility", visible: true },
    { action: "unpin", ...locator },
  ]);
  expect(noteReads).toEqual(["fixture-rotated", "fixture-rotated"]);
  expect(sideEffects).toEqual([]);
  await page.unrouteAll({ behavior: "wait" });
});

for (const loss of ["withdrawn", "forbidden"] as const) {
  test(`clears an open private note after a claim refresh (${loss}) and waits for explicit reopening`, async ({
    page,
  }) => {
    const chinese = loss === "forbidden";
    if (chinese) {
      await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
      await page.emulateMedia({ colorScheme: "dark" });
      await page.setViewportSize({ width: 640, height: 460 });
    }
    const emit = await mockWorkspaceEvents(page, workspace);
    let cursor = 0;
    let noteReads = 0;
    await page.route("**/api/inbox", async (route) => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        json: {
          ...(await response.json()),
          review_identity: { workspace_id: workspace },
          workspace_events: { workspace_id: workspace, cursor: String(cursor), coverage: "workspace-writes-v1" },
        },
      });
    });
    await page.route("**/api/proof-note-pins", (route) => {
      expect(route.request().method()).toBe("GET");
      if (cursor === 1 && loss === "forbidden") return route.fulfill({ status: 403, json: { error: "forbidden" } });
      return route.fulfill({ json: { available: true, visible: true, pins: cursor === 1 ? [] : [pin] } });
    });
    await page.route(/\/api\/proof-note-pins\/note\?/, (route) => {
      noteReads++;
      return route.fulfill({ json: { note: { ...pin, text } } });
    });
    const refreshClaim = () =>
      emit({
        id: String(++cursor),
        type: "workspace.changed",
        schema_version: 1,
        workspace_id: workspace,
        occurred_at: new Date().toISOString(),
        actor: { kind: "system", id: null },
        subject: { kind: "workspace", id: workspace },
        data: { area: "claim", claim_id: claim },
      });

    await page.goto("/#session=fixture");
    const card = page.locator(`.project-canvas-plot button[data-claim-id="${claim}"]`);
    const note = page.getByRole("dialog", { name: chinese ? "已固定笔记" : "Pinned note", exact: true });
    await expect(card).toHaveAttribute("data-pinned-note-count", "1");
    await openPinnedNote(page, chinese);
    await expect(note).toContainText(text);
    await refreshClaim();
    await expect(note).toHaveCount(0);
    await expect(page.getByText(text, { exact: true })).toHaveCount(0);
    await expect(card).not.toHaveAttribute("data-pinned-note-count", "1");
    if (loss === "withdrawn") {
      await expect(page.getByRole("button", { name: "Browse pinned notes" })).toBeDisabled();
    } else {
      await expect(page.getByRole("region", { name: "已固定的私有笔记" })).toHaveCount(0);
    }

    await refreshClaim();
    await expect(card).toHaveAttribute("data-pinned-note-count", "1");
    await expect(note).toHaveCount(0);
    expect(noteReads).toBe(1);
    await openPinnedNote(page, chinese);
    await expect(note).toContainText(text);
    expect(noteReads).toBe(2);
    await page.unrouteAll({ behavior: "wait" });
  });
}
