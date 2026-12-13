import { expect, test, type Page } from "@playwright/test";

// #94: Automation leads with New automation and templates; a rule runs only after its exact proposal is approved.
const READY = "11111111-1111-4111-8111-111111111111";
const BLOCKED = "33333333-3333-4333-8333-333333333333";
const POLICY = "44444444-4444-4444-8444-444444444444";
const FINGERPRINT = "c".repeat(64);

const templates = {
  templates: [
    {
      id: "lean-reuse",
      claims: [
        { claim_id: READY, title: "Ready claim", missing: null },
        { claim_id: BLOCKED, title: "Unconfirmed claim", missing: "lean_statement" },
      ],
    },
    { id: "observe", claims: [{ claim_id: READY, title: "Ready claim", missing: null }] },
  ],
};
const review = {
  policy_id: POLICY,
  claim_id: READY,
  claim_title: "Ready claim",
  fingerprint: FINGERPRINT,
  state: "awaiting_approval",
  approved: false,
  stopped: false,
  template: "lean-reuse",
  metric: "exact-closure",
  actions: [],
  model_rounds: 0,
  budget_seconds: 0,
  max_rounds: 0,
};

async function openAutomation(page: Page) {
  await page.goto("/#session=fixture");
  await page
    .locator("nav.rail")
    .getByRole("link", { name: /^Automation/ })
    .click();
}

for (const colorScheme of ["light", "dark"] as const) {
  test(`an empty project starts from a template and approves the exact proposal in ${colorScheme}`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme });
    const writes: { path: string; body: unknown }[] = [];
    let approvalFails = true;
    await page.route("**/api/progress", (route) => route.fulfill({ json: { policies: [] } }));
    await page.route("**/api/automation", (route) => route.fulfill({ json: templates }));
    await page.route("**/api/automation/*", (route) => {
      const path = new URL(route.request().url()).pathname;
      writes.push({ path, body: route.request().postDataJSON() });
      if (path.endsWith("/propose")) return route.fulfill({ json: review });
      if (approvalFails) {
        approvalFails = false;
        return route.fulfill({ status: 409, json: { error: "automation.worker_unavailable" } });
      }
      return route.fulfill({ json: { ...review, approved: true, run: "started" } });
    });
    await openAutomation(page);

    const main = page.getByRole("main");
    await expect(main.getByRole("heading", { name: "No automations yet", exact: true })).toBeVisible();
    await expect(page.locator(".section-nav").getByRole("link", { name: /^All rules/ })).toHaveCount(0);
    await expect(main.getByText("research-multiplier", { exact: false })).toHaveCount(0);
    await expect(main.getByRole("button", { name: "New automation", exact: true })).toBeVisible();

    await main.getByRole("button", { name: /^Reuse and reduce Lean proofs/ }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("heading", { name: "Choose a claim", exact: true })).toBeVisible();
    const blocked = dialog.getByRole("button", { name: /^Unconfirmed claim/ });
    await expect(blocked).toBeDisabled();
    await expect(blocked).toContainText("Confirm its exact Lean statement first");
    await dialog.getByRole("button", { name: /^Ready claim/ }).click();

    // Choosing a claim records a proposal for review; it does not approve or run anything.
    await expect(dialog.getByRole("heading", { name: "Review and approve", exact: true })).toBeVisible();
    expect(writes.map(({ path }) => path)).toEqual(["/api/automation/propose"]);
    expect(writes[0]!.body).toEqual({ claim_id: READY, template: "lean-reuse" });
    await expect(dialog.getByText("Nothing runs until you approve this exact rule.")).toBeVisible();
    await expect(dialog.getByText("Ready claim", { exact: true })).toBeVisible();
    await expect(dialog.getByText("None", { exact: true })).toBeVisible();

    const approve = dialog.getByRole("button", { name: "Approve and run", exact: true });
    await approve.click();
    await expect(dialog.getByRole("alert")).toContainText("worker logins are missing");
    await approve.click();
    await expect(dialog).toBeHidden();
    await expect(main.getByRole("status")).toHaveText("Approved. The first run has started.");
    expect(writes.at(-1)).toEqual({
      path: "/api/automation/approve",
      body: { policy_id: POLICY, fingerprint: FINGERPRINT, reason: "Run this rule on the selected claim." },
    });
  });
}

const savedRules = [
  {
    title: "Reuse and reduce Lean proofs",
    policy: { actions: [], lean: { model_rounds: 0 } },
    facts: ["Makes no model calls.", "Lean reductions and reuse of checked proofs"],
  },
  {
    title: "Lean proof search with a model",
    policy: { actions: [], lean: { model_rounds: 3 }, lean_model_rounds: 1 },
    facts: ["Up to 3 model rounds"],
  },
  {
    title: "On-device Lean proof search",
    policy: { actions: [], lean: { model_rounds: 1, private_model: { provider: "fixture" } } },
    facts: ["Up to 1 model round"],
  },
  {
    title: "Lean proof search with a model",
    policy: { actions: [], lean: { model_rounds: 4, route_parallelism: 2, route_stall_limit: 1 } },
    facts: ["Up to 2 simultaneous routes.", "Up to 4 model calls across all routes"],
  },
  {
    title: "On-device Lean proof search",
    policy: {
      actions: [],
      lean: { model_rounds: 5, route_parallelism: 3, route_stall_limit: 2, private_model: { provider: "fixture" } },
    },
    facts: ["Up to 3 simultaneous routes.", "Up to 5 model calls across all routes"],
  },
  {
    title: "Deterministic proof",
    policy: { actions: ["prove", "await-review", "snapshot"], max_rounds: 2, budget_seconds: 124 },
    facts: ["Wait for review", "Up to 124 seconds", "Up to 2 proof rounds"],
  },
];

for (const { title, policy, facts } of savedRules) {
  test(`review a saved ${title} rule with ${facts[0]}`, async ({ page }) => {
    const saved = {
      id: POLICY,
      claim_id: READY,
      claim_title: "Ready claim",
      state: "awaiting_approval",
      policy_sha256: FINGERPRINT,
      policy,
    };
    const approvals: unknown[] = [];
    await page.route("**/api/progress", (route) => route.fulfill({ json: { policies: [saved] } }));
    await page.route("**/api/automation/approve", (route) => {
      approvals.push(route.request().postDataJSON());
      return route.fulfill({ json: { ...review, approved: true, run: "waiting" } });
    });
    await openAutomation(page);
    const card = page.locator(".policy-card");
    await expect(card.getByText(title, { exact: true })).toBeVisible();
    await card.getByRole("button", { name: "Review and approve" }).click();
    const dialog = page.getByRole("dialog");
    for (const fact of facts) await expect(dialog).toContainText(fact);
    await expect(dialog).not.toContainText("Observe only");
    if ("lean" in policy && policy.lean?.model_rounds) {
      await expect(dialog).not.toContainText("Makes no model calls");
      await expect(dialog).not.toContainText("per pass");
    }
    expect(approvals).toEqual([]);
    await dialog.getByRole("button", { name: "Approve and run" }).click();
    await expect(dialog).toBeHidden();
    expect(approvals).toEqual([
      { policy_id: POLICY, fingerprint: FINGERPRINT, reason: "Run this rule on the selected claim." },
    ]);
  });
}

test("rules waiting for approval are reviewed in place, and a running rule is stopped with a reason", async ({
  page,
}) => {
  const writes: { path: string; body: unknown }[] = [];
  let stopFails = true;
  const base = {
    claim_id: READY,
    claim_title: "Ready claim",
    proposed_at: "2026-11-20T02:00:00Z",
    approved_by: null,
    approved_at: null,
    stopped_at: null,
    stop_reason: null,
    last_run_at: null,
    last_status: null,
    last_reason: null,
  };
  const policies = [
    {
      ...base,
      id: POLICY,
      state: "awaiting_approval",
      policy: { metric: "exact-closure", actions: [] },
      policy_sha256: FINGERPRINT,
    },
    {
      ...base,
      id: "55555555-5555-4555-8555-555555555555",
      state: "running",
      approved_by: "Trellin local researcher",
      approved_at: "2026-11-20T02:05:00Z",
      policy: { metric: "exact-closure", actions: ["lean"] },
      policy_sha256: "d".repeat(64),
    },
  ];
  await page.route("**/api/progress", (route) => route.fulfill({ json: { policies } }));
  await page.route("**/api/automation/*", (route) => {
    const path = new URL(route.request().url()).pathname;
    writes.push({ path, body: route.request().postDataJSON() });
    if (path.endsWith("/stop") && stopFails) {
      stopFails = false;
      return route.fulfill({ status: 409, json: { error: "automation.stale" } });
    }
    return route.fulfill({ json: { ...review, approved: true, stopped: path.endsWith("/stop"), run: "waiting" } });
  });
  await openAutomation(page);

  const main = page.getByRole("main");
  await expect(page.locator(".section-nav").getByRole("link", { name: /^Waiting for approval/ })).toBeVisible();
  await expect(main.getByRole("button", { name: "New automation", exact: true })).toBeVisible();
  const cards = main.locator(".policy-card");
  await expect(cards).toHaveCount(2);

  await cards.nth(0).getByRole("button", { name: "Review and approve", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "Review and approve", exact: true })).toBeVisible();
  await expect(dialog.getByText("Observe only", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Approve and run", exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(main.getByRole("status")).toHaveText("Approved. It runs when the current proof work finishes.");
  expect(writes[0]).toMatchObject({
    path: "/api/automation/approve",
    body: { policy_id: POLICY, fingerprint: FINGERPRINT },
  });

  const running = cards.nth(1);
  await running.getByRole("button", { name: "Stop", exact: true }).click();
  const stop = running.getByRole("group", { name: "Stop" });
  await expect(stop.getByText("Stopping keeps its results and run history.")).toBeVisible();
  await stop.getByRole("textbox", { name: "Why stop this rule" }).fill("Enough for now.");
  await stop.getByRole("button", { name: "Stop rule", exact: true }).click();
  await expect(stop.getByRole("alert")).toHaveText("This rule changed. Review it again.");
  await stop.getByRole("button", { name: "Stop rule", exact: true }).click();
  await expect(stop).toBeHidden();
  expect(writes.at(-1)).toEqual({
    path: "/api/automation/stop",
    body: { policy_id: "55555555-5555-4555-8555-555555555555", reason: "Enough for now." },
  });
});

for (const language of ["en", "zh-CN"]) {
  test(`saved automation states use readable labels in ${language}`, async ({ page }) => {
    await page.addInitScript((value) => window.localStorage.setItem("research-multiplier-language", value), language);
    const states = [
      "awaiting_approval",
      "scope_unavailable",
      "conflicting_receipts",
      "needs_reopen",
      "resolved",
      "review_returned",
      "waiting_review",
      "waiting_verifier",
      "waiting_retry",
      "route_stopped",
      "awaiting_evidence",
      "checker_unavailable",
      "budget_exhausted",
      "needs_plan",
      "waiting_dependency",
      "stopped",
    ];
    const policies = states.map((state, index) => ({
      id: String(index),
      claim_id: READY,
      claim_title: "Sample " + index,
      state,
      approved_at: index ? "2026-11-20T02:00:00Z" : null,
      stopped_at: state === "stopped" ? "2026-11-20T02:01:00Z" : null,
      policy: { actions: [] },
    }));
    await page.route("**/api/progress", (route) => route.fulfill({ json: { policies } }));
    await page.goto("/#session=fixture");
    await page
      .locator("nav.rail")
      .getByRole("link", { name: /^(Automation|自动化)/ })
      .click();
    const labels = page.locator(".policy-card .facts > dd:first-of-type");
    await expect(labels).toHaveCount(states.length);
    await expect(labels.first()).toHaveText(language === "en" ? "Waiting for approval" : "待批准");
    const displayed = await labels.allTextContents();
    expect(displayed.filter((label) => !label || states.includes(label))).toEqual([]);
  });
}

test("a connected model requires the dedicated proof task confirmation", async ({ page }) => {
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST") writes.push(new URL(request.url()).pathname);
  });
  const saved = {
    id: POLICY,
    claim_id: READY,
    claim_title: "Ready claim",
    state: "awaiting_approval",
    policy_sha256: FINGERPRINT,
    policy: { actions: [], lean: { model_rounds: 2, public_model: { provider: "fixture" } } },
  };
  await page.route("**/api/progress", (route) => route.fulfill({ json: { policies: [saved] } }));
  await page.route("**/api/proof-task?*", (route) => route.fulfill({ status: 403, json: { error: "missing" } }));
  await openAutomation(page);
  const card = page.locator(".policy-card");
  await expect(card).toBeVisible();
  await expect(card.getByRole("button", { name: "Review and approve" })).toHaveCount(0);
  await card.getByRole("button", { name: "Review in proof task" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve and run" })).toHaveCount(0);
  expect(writes.filter((path) => path.startsWith("/api/automation/") || path === "/api/proof-task/start")).toEqual([]);
});

test("Automation opens the exact on-device proof scope and submits its shared route limits", async ({ page }) => {
  await page.route("**/api/progress", (route) => route.fulfill({ json: { policies: [] } }));
  await page.route("**/api/automation", (route) =>
    route.fulfill({
      json: {
        templates: [
          { id: "lean-reuse", claims: [{ claim_id: READY, title: "Ready claim", missing: null, local_routes: true }] },
        ],
      },
    }),
  );
  await page.route("**/api/proof-task?*", (route) =>
    route.fulfill({
      json: {
        claim_id: READY,
        title: "Ready claim",
        state: "ready",
        can_start: true,
        can_stop: false,
        blocker: null,
        local_model_allowed: true,
        external_model_allowed: false,
        decisions: [],
        scope: { token: FINGERPRINT, proposition: "True", basis: [], omitted_basis: 0 },
        policy: null,
        receipt: null,
        adopted: false,
      },
    }),
  );
  const starts: unknown[] = [];
  await page.route("**/api/proof-task/start", (route) => {
    starts.push(route.request().postDataJSON());
    return route.fulfill({ json: { policy_id: POLICY } });
  });
  await openAutomation(page);
  await page.getByRole("button", { name: /^Reuse and reduce Lean proofs/ }).click();
  await page.getByRole("button", { name: "Configure on-device proof routes for Ready claim" }).click();
  const form = page.getByRole("dialog");
  await expect(form.getByRole("heading", { name: "Ready claim" })).toBeVisible();
  await expect(form.getByRole("combobox", { name: "Maximum simultaneous proof routes" })).toHaveCount(0);
  await form.getByRole("combobox", { name: "Maximum on-device model rounds" }).selectOption("2");
  await form.getByRole("combobox", { name: "Maximum simultaneous proof routes" }).selectOption("2");
  await form.getByRole("combobox", { name: "Stalled checkpoints before pausing a route" }).selectOption("1");
  await form.getByRole("textbox").fill("Authorize two fixture routes.");
  expect(starts).toEqual([]);
  await form.getByRole("checkbox").check();
  await form.getByRole("button", { name: "Authorize and start" }).click();
  await expect
    .poll(() => starts)
    .toEqual([
      {
        claim_id: READY,
        token: FINGERPRINT,
        model_rounds: 2,
        route_parallelism: 2,
        route_stall_limit: 1,
        reason: "Authorize two fixture routes.",
      },
    ]);
});
