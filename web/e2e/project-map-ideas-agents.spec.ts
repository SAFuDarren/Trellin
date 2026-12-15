import { expect, test } from "@playwright/test";
import { FIXTURE_CLAIM_TITLE, mapClaim, openAddEntry } from "./project-map";
import { fixtureRunId, researchIssue, workspace } from "./squad-run-fixture";
import { mockWorkspaceEvents } from "./workspace-events";

const FIXTURE_CLAIM_ID = "11111111-1111-4111-8111-111111111111";
const OTHER_CLAIM_TITLE = "单射映射的复合";

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

test.afterEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

for (const viewport of [
  { width: 1280, height: 800 },
  { width: 640, height: 460 },
]) {
  test(`Fit to window includes saved and automatic idea positions at ${viewport.width}×${viewport.height} (#558)`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize(viewport);
    const path = "/api/project-canvas/ideas";
    const saved = await request.post(path, {
      data: { action: "create", title: "Distant direction", x: -4800, y: 3200 },
    });
    expect(saved.ok()).toBeTruthy();
    const automatic = await request.post(path, {
      data: { action: "create", title: "Follow up", anchor_claim_id: FIXTURE_CLAIM_ID },
    });
    expect(automatic.ok()).toBeTruthy();
    await page.goto("/#session=fixture");
    const distant = page.getByRole("button", { name: "Idea: Distant direction" });
    const nearby = page.getByRole("button", { name: "Idea: Follow up" });
    const claim = mapClaim(page, FIXTURE_CLAIM_TITLE);
    await expect(distant).toBeAttached();
    await expect(nearby).toBeAttached();
    await expect(claim).toBeAttached();
    const map = page.locator(".project-canvas");
    await map.getByRole("button", { name: "Zoom to 100%" }).click();
    await expect(distant).not.toBeInViewport();
    await map.getByRole("button", { name: "Fit to window" }).click();
    for (const card of [distant, nearby, claim]) await expect(card).toBeInViewport({ ratio: 0.99 });
    await map.getByRole("button", { name: "Zoom to 100%" }).click();
    await map.locator(".project-canvas-stage").press("0");
    await expect(distant).toBeInViewport({ ratio: 0.99 });
    await expect(claim).toBeInViewport({ ratio: 0.99 });
    expect((await (await request.get(path)).json()).ideas).toEqual((await automatic.json()).ideas);
  });
}

test("an idea-only map opens on the idea and restores the empty prompt after archive (#558)", async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 640, height: 460 });
  await page.route("**/api/claims", (route) => route.fulfill({ json: { claims: [], claim_id: null } }));
  await page.route("**/api/project-canvas/claims", (route) => route.fulfill({ json: { claims: [] } }));
  await page.route("**/api/atlas", (route) => route.fulfill({ json: { claims: [] } }));
  const saved = await request.post("/api/project-canvas/ideas", {
    data: { action: "create", title: "First direction", x: 3800, y: -2200 },
  });
  expect(saved.ok()).toBeTruthy();
  await page.goto("/#session=fixture");
  const idea = page.getByRole("button", { name: "Idea: First direction" });
  await expect(idea).toBeAttached();
  await expect(page.locator(".map-drop")).toHaveCount(0);
  await expect(idea).toBeInViewport({ ratio: 0.99 });
  await idea.click();
  await page.getByRole("button", { name: "Archive idea" }).click();
  await expect(idea).toHaveCount(0);
  await expect(page.locator(".map-drop")).toBeVisible();
});

test("adds typed research ideas anchored to existing results, labels links, and shows live named-Agent badges", async ({
  page,
}) => {
  await mockWorkspaceEvents(page, workspace);

  await page.route("**/api/project-canvas/active-agents", (route) =>
    route.fulfill({
      json: {
        agents: [
          {
            claim_id: FIXTURE_CLAIM_ID,
            run_id: fixtureRunId,
            offer_id: researchIssue.id,
            agent_id: "11111111-1111-4111-8111-111111111111",
            agent_name: "Methods Agent",
            role: "executor",
            stage: "execute",
            state: "running",
            issue_title: "Check mixing bound extension",
          },
        ],
      },
    }),
  );

  await page.goto("/#session=fixture");
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeVisible();

  // Live named-Agent badge surfaces on the claim card and links directly to the active Squad run.
  const agentBadge = page.locator(".project-canvas-agent-badge");
  await expect(agentBadge).toBeVisible();
  await expect(agentBadge).toContainText("Methods Agent · Execution");
  await expect(agentBadge).toHaveAttribute("href", `#agent-work/research-issues/run/${fixtureRunId}`);

  // Create an Extension idea anchored to the main claim with a potential link to a second result.
  await openAddEntry(page, "New research idea…");
  const dialog = page.getByRole("dialog", { name: "New research idea", exact: true });
  await dialog.getByLabel("Idea title").fill("Relax stationarity assumption");
  await dialog.getByLabel("Relation to existing result").selectOption("extension");
  await dialog.getByLabel("Builds on result").selectOption({ label: FIXTURE_CLAIM_TITLE });
  await dialog.getByRole("checkbox", { name: OTHER_CLAIM_TITLE }).check();
  await dialog.getByLabel("Notes and reasoning").fill("Explore weakening the mixing condition.");
  await dialog.getByRole("button", { name: "Add idea to map" }).click();
  await expect(dialog).toBeHidden();

  // Idea card and both dashed relation connectors appear on the Project Map.
  const ideaCard = page.getByRole("button", { name: "Extension: Relax stationarity assumption" });
  await expect(ideaCard).toBeVisible();
  await expect(page.locator('.project-canvas-paths [data-idea-link="true"]')).toHaveCount(2);

  // Clicking the idea opens the editor, lets the user change relation to Corollary, and offers Turn into research issue.
  await ideaCard.click();
  const editDialog = page.getByRole("dialog", { name: "Edit research idea", exact: true });
  await expect(editDialog.getByRole("link", { name: "Turn into research issue" })).toHaveAttribute(
    "href",
    `#agent-work/research-issues/new/${FIXTURE_CLAIM_ID}`,
  );
  await editDialog.getByLabel("Relation to existing result").selectOption("corollary");
  await editDialog.getByRole("button", { name: "Save idea" }).click();
  await expect(editDialog).toBeHidden();
  await expect(page.getByRole("button", { name: "Corollary: Relax stationarity assumption" })).toBeVisible();

  // Label a curated link between two results with an explicit relationship type.
  await mapClaim(page, FIXTURE_CLAIM_TITLE).focus();
  await page.keyboard.press("l");
  await mapClaim(page, OTHER_CLAIM_TITLE).click();
  const linkEdge = page.locator(".project-canvas-link").first();
  await linkEdge.focus();
  await page.keyboard.press("Enter");
  const relationSelect = page.getByLabel("Relationship type");
  await relationSelect.selectOption("extends");
  await expect(page.locator(".project-canvas-link-badge")).toHaveText("Extends");

  // Archiving the idea hides it from the active map cleanly.
  await page.getByRole("button", { name: "Corollary: Relax stationarity assumption" }).click();
  const archiveDialog = page.getByRole("dialog", { name: "Edit research idea", exact: true });
  await archiveDialog.getByRole("button", { name: "Archive idea" }).click();
  await expect(archiveDialog).toBeHidden();
  await expect(page.getByRole("button", { name: "Corollary: Relax stationarity assumption" })).toHaveCount(0);
});

for (const locale of [
  {
    code: "en",
    fit: "Fit to window",
    find: "Find claim",
    search: "Search claims on map",
    zoomReset: "Zoom to 100%",
    link: "Link selected claim",
    cancelLink: "Cancel link",
  },
  {
    code: "zh-CN",
    fit: "适合窗口",
    find: "查找课题",
    search: "搜索图谱中的课题",
    zoomReset: "缩放到 100%",
    link: "连接所选课题",
    cancelLink: "取消连线",
  },
] as const) {
  for (const viewport of [
    { width: 640, height: 460 },
    { width: 1440, height: 900 },
  ]) {
    test(`Find claim reveals a readable card in view after fitting a dispersed map (${locale.code}, ${viewport.width}×${viewport.height}) (#585)`, async ({
      page,
      request,
    }) => {
      await page.setViewportSize(viewport);
      const path = "/api/project-canvas/ideas";
      expect(
        (await request.post(path, { data: { action: "create", title: "Distant direction", x: -4800, y: 3200 } })).ok(),
      ).toBeTruthy();
      expect(
        (
          await request.post(path, {
            data: { action: "create", title: "Follow up", anchor_claim_id: FIXTURE_CLAIM_ID },
          })
        ).ok(),
      ).toBeTruthy();

      await page.goto("/#session=fixture");
      if (locale.code === "zh-CN") {
        await page.evaluate(() => {
          location.hash = "#settings";
        });
        await page.getByRole("button", { name: "简体中文", exact: true }).click();
        await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
        await page.evaluate(() => {
          location.hash = "#workbench";
        });
      }

      const map = page.locator(".project-canvas");
      const stage = map.locator(".project-canvas-stage");
      const distant = map.locator(".project-canvas-idea-node").filter({ hasText: "Distant direction" });
      const target = mapClaim(page, OTHER_CLAIM_TITLE);
      await expect(distant).toBeAttached();
      await expect(target).toBeAttached();

      // Fit the dispersed map to window so cards shrink well below readable scale.
      await map.getByRole("button", { name: locale.fit, exact: true }).click();
      await expect(distant).toBeInViewport({ ratio: 0.99 });

      // Find claim with the keyboard so the inspector opens and narrows the canvas.
      const findButton = map.getByRole("button", { name: locale.find, exact: true });
      await findButton.focus();
      await findButton.press("Enter");
      const search = page.getByRole("combobox", { name: locale.search, exact: true });
      await expect(search).toBeFocused();
      await search.fill(OTHER_CLAIM_TITLE);
      await expect(page.getByRole("option", { name: OTHER_CLAIM_TITLE, exact: true })).toBeVisible();
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("Enter");

      await expect(target).toBeFocused();
      await expect(target).toHaveAttribute("aria-pressed", "true");

      async function expectReadableWithinStage(minWidth: number, minHeight: number) {
        await expect
          .poll(async () => {
            const cardBox = await target.boundingBox();
            const stageBox = await stage.boundingBox();
            if (!cardBox || !stageBox) return null;
            return {
              readable: cardBox.width >= minWidth && cardBox.height >= minHeight,
              inside:
                cardBox.x >= stageBox.x - 1 &&
                cardBox.x + cardBox.width <= stageBox.x + stageBox.width + 1 &&
                cardBox.y >= stageBox.y - 1 &&
                cardBox.y + cardBox.height <= stageBox.y + stageBox.height + 1,
            };
          })
          .toEqual({ readable: true, inside: true });
      }

      await expectReadableWithinStage(90, 36);

      // Zooming to 100% from the revealed card keeps it readable and inside the actual canvas.
      await map.getByRole("button", { name: locale.zoomReset, exact: true }).click();
      await expectReadableWithinStage(180, 72);

      // Manual pan moves the card and stays put without snapping back.
      const beforePan = await target.boundingBox();
      expect(beforePan).not.toBeNull();
      const stageBox = await stage.boundingBox();
      expect(stageBox).not.toBeNull();
      await page.mouse.move(stageBox!.x + 12, stageBox!.y + 12);
      await page.mouse.wheel(40, 25);
      await expect
        .poll(async () => {
          const afterPan = await target.boundingBox();
          return afterPan ? Math.hypot(afterPan.x - beforePan!.x, afterPan.y - beforePan!.y) : 0;
        })
        .toBeGreaterThan(20);

      // Deliberate overview zoom (Fit to window) still works after finding a claim.
      await map.getByRole("button", { name: locale.fit, exact: true }).click();
      await expect(distant).toBeInViewport({ ratio: 0.99 });
      await expect(target).toBeInViewport({ ratio: 0.99 });

      // Finding a claim while a link is pending must never complete the pending link.
      await map.getByRole("button", { name: locale.link, exact: true }).click();
      const cancelLink = map.getByRole("button", { name: locale.cancelLink, exact: true });
      await expect(cancelLink).toBeVisible();
      await findButton.press("Enter");
      await search.fill(FIXTURE_CLAIM_TITLE);
      await expect(page.getByRole("option", { name: FIXTURE_CLAIM_TITLE, exact: true })).toBeVisible();
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("Enter");
      await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeFocused();
      await expect(cancelLink).toBeVisible();
      await expect(map.locator("[data-research-link]")).toHaveCount(0);
    });
  }
}
