import { expect, test, type Page } from "@playwright/test";
import type { AutomationInput, AutomationReview } from "../src/api/automation";
import { formatViolations, layoutViolations } from "./layout-invariants";

// #94: Automation leads with New automation and templates; a rule runs only after its exact proposal is approved.
const READY = "11111111-1111-4111-8111-111111111111";
const BLOCKED = "33333333-3333-4333-8333-333333333333";
const POLICY = "44444444-4444-4444-8444-444444444444";
const FINGERPRINT = "c".repeat(64);

const PACKET = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const LEAN = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const NEXT_POLICY = "55555555-5555-4555-8555-555555555555";
const NEXT_FINGERPRINT = "d".repeat(64);
const ready = {
  claim_id: READY,
  title: "Ready claim",
  statement: "Every natural number equals itself.",
  missing: null,
  packet_id: PACKET,
  packet_sha256: "a".repeat(64),
  proof_available: true,
};
const blocked = {
  claim_id: BLOCKED,
  title: "Unconfirmed claim",
  missing: null,
  packet_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
  proof_available: false,
};
const templates = {
  templates: [
    {
      id: "lean-reuse",
      claims: [
        { ...ready, lean_statement_id: LEAN },
        { ...blocked, missing: "lean_statement" },
      ],
    },
    { id: "observe", claims: [ready, blocked] },
  ],
};
const review: AutomationReview = {
  policy_id: POLICY,
  claim_id: READY,
  claim_title: "Ready claim",
  fingerprint: FINGERPRINT,
  packet_id: PACKET,
  packet_sha256: ready.packet_sha256,
  statement: ready.statement,
  priority: 0,
  lean_statement_id: LEAN,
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
    .getByRole("link", { name: /^(Automation|自动化)/ })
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

    const template = main.getByRole("button", { name: /^Reuse and reduce Lean proofs/ });
    await expect(template).toContainText("Runs once when you approve it");
    await expect(main.getByRole("button", { name: /^Watch verified evidence/ })).toContainText(
      "Checks once when you approve it",
    );
    await template.click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("heading", { name: "Choose a claim", exact: true })).toBeVisible();
    const blocked = dialog.getByRole("button", { name: /^Unconfirmed claim/ });
    await expect(blocked).toBeDisabled();
    await expect(blocked).toContainText("Confirm its exact Lean statement first");
    await dialog.getByRole("button", { name: /^Ready claim/ }).click();

    await expect(dialog.getByRole("combobox", { name: "Claim", exact: true })).toHaveValue(READY);
    await expect(dialog.getByRole("combobox", { name: "What runs", exact: true })).toHaveValue("lean-reuse");
    await expect(dialog).toContainText("It makes no model calls.");
    await expect(dialog).toContainText(ready.statement);
    await expect(dialog.getByRole("spinbutton", { name: "Proof rounds" })).toHaveCount(0);
    expect(writes).toEqual([]);
    await dialog.getByRole("button", { name: "Review proposal", exact: true }).click();

    // Only the explicit review step records the proposal. Approval is a separate write.
    await expect(dialog.getByRole("heading", { name: "Review and approve", exact: true })).toBeVisible();
    expect(writes.map(({ path }) => path)).toEqual(["/api/automation/propose"]);
    expect(writes[0]!.body).toEqual({
      claim_id: READY,
      template: "lean-reuse",
      packet_id: PACKET,
      priority: 0,
      lean_statement_id: LEAN,
    });
    await expect(dialog.getByText("Nothing runs until you approve this exact rule.")).toBeVisible();
    await expect(dialog.getByText("Ready claim", { exact: true })).toBeVisible();
    await expect(dialog.getByText("None", { exact: true })).toBeVisible();

    const approve = dialog.getByRole("button", { name: "Approve and run", exact: true });
    await approve.click();
    await expect(dialog.getByRole("alert")).toContainText("Check project access");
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
  await expect(main.getByRole("status")).toHaveText(
    "Approved. Another task is running. This rule can run on a later check.",
  );
  expect(writes[0]).toMatchObject({
    path: "/api/automation/approve",
    body: { policy_id: POLICY, fingerprint: FINGERPRINT },
  });

  const running = cards.nth(1);
  await running.getByRole("button", { name: "Remove automation", exact: true }).click();
  const stop = running.getByRole("group", { name: "Remove automation" });
  await expect(stop.getByText("Stopping is permanent. Results and run history stay available.")).toBeVisible();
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
      "ready",
      "running",
      "future_state",
      "waiting_retry",
      "route_stopped",
      "awaiting_evidence",
      "checker_unavailable",
      "budget_exhausted",
      "needs_plan",
      "waiting_dependency",
      "paused",
      "stopped",
    ];
    const policies = states.map((state, index) => ({
      id: String(index),
      claim_id: READY,
      claim_title: "Sample " + index,
      state,
      paused: state === "paused",
      pause_revision: state === "paused" ? 1 : 0,
      last_run_at: state === "ready" ? "2026-11-20T02:00:00Z" : null,
      last_status: state === "ready" ? "budget_exhausted" : null,
      last_reason: state === "ready" ? "goal_call_budget" : null,
      approved_at: index ? "2026-11-20T02:00:00Z" : null,
      stopped_at: state === "stopped" ? "2026-11-20T02:01:00Z" : null,
      policy: { actions: [] },
    }));
    await page.route("**/api/progress", (route) => route.fulfill({ json: { policies } }));
    await openAutomation(page);
    await expect(page.locator(".policy-card .name > strong")).toHaveText(policies.map((policy) => policy.claim_title));
    await checkAutomationLayout(page);
    const labels = page.locator(".policy-card .facts > dd:first-of-type");
    await expect(labels).toHaveCount(states.length);
    await expect(labels.first()).toHaveText(language === "en" ? "Waiting for approval" : "待批准");
    await expect(labels.nth(states.indexOf("paused"))).toHaveText(language === "en" ? "Paused" : "已暂停");
    await expect(labels.nth(states.indexOf("ready"))).toHaveText(language === "en" ? "Ready to run" : "可以运行");
    await expect(labels.nth(states.indexOf("running"))).toHaveText(language === "en" ? "Running" : "运行中");
    await expect(labels.nth(states.indexOf("future_state"))).toHaveText(
      language === "en" ? "Status unavailable" : "状态暂不可用",
    );
    const readyRule = page.locator(".policy-card").nth(states.indexOf("ready"));
    const latest = readyRule.locator(".facts > dd").nth(1);
    await expect(latest).toContainText(
      language === "en" ? "The model call limit for this goal was reached" : "该目标的模型调用次数已达上限",
    );
    await expect(latest).not.toContainText(/budget_exhausted|goal_call_budget/);
    const original = readyRule.getByText("budget_exhausted · goal_call_budget", { exact: true });
    await expect(original).toBeHidden();
    await readyRule.getByText(language === "en" ? "Original record" : "原始记录", { exact: true }).click();
    await expect(original).toBeVisible();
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

async function proposalProject(page: Page, existing?: "approved" | "stopped") {
  const proposals: AutomationInput[] = [];
  const approvals: unknown[] = [];
  await page.route("**/api/progress", (route) => route.fulfill({ json: { policies: [] } }));
  await page.route("**/api/automation", (route) => route.fulfill({ json: templates }));
  await page.route("**/api/automation/propose", (route) => {
    const input: AutomationInput = route.request().postDataJSON();
    proposals.push(input);
    const first = proposals.length === 1;
    const proposal: AutomationReview = {
      ...review,
      lean_statement_id: null,
      ...input,
      actions: input.template === "proof" ? ["prove", "await-review", "snapshot"] : [],
      policy_id: first ? POLICY : NEXT_POLICY,
      fingerprint: first ? FINGERPRINT : NEXT_FINGERPRINT,
      approved: Boolean(existing),
      stopped: existing === "stopped",
      state: existing === "stopped" ? "stopped" : existing === "approved" ? "active" : "awaiting_approval",
    };
    return route.fulfill({ json: proposal });
  });
  await page.route("**/api/automation/approve", (route) => {
    approvals.push(route.request().postDataJSON());
    return route.fulfill({ json: { ...review, approved: true, run: "started" } });
  });
  await openAutomation(page);
  return { proposals, approvals };
}

test("a blank rule needs an eligible claim, an action and whole-number limits before review", async ({ page }) => {
  const { proposals, approvals } = await proposalProject(page);
  await page.getByRole("button", { name: "New automation", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Start blank", exact: true }).click();
  const claim = dialog.getByRole("combobox", { name: "Claim", exact: true });
  const action = dialog.getByRole("combobox", { name: "What runs", exact: true });
  const priority = dialog.getByRole("spinbutton", { name: "Priority", exact: true });
  const submit = dialog.getByRole("button", { name: "Review proposal", exact: true });
  await expect(claim).toHaveValue("");
  await expect(action).toHaveValue("");
  await expect(submit).toBeDisabled();
  await claim.selectOption(BLOCKED);
  await expect(submit).toBeDisabled();
  await action.selectOption("lean-reuse");
  await expect(dialog).toContainText("Confirm its exact Lean statement first");
  await expect(submit).toBeDisabled();
  await action.selectOption("proof");
  await expect(dialog).toContainText("No deterministic proof solver is available");
  await expect(submit).toBeDisabled();
  await claim.selectOption(READY);
  await expect(submit).toBeEnabled();
  const rounds = dialog.getByRole("spinbutton", { name: "Proof rounds" });
  const attempts = dialog.getByRole("spinbutton", { name: "Attempts per round" });
  const timeout = dialog.getByRole("spinbutton", { name: "Seconds per attempt" });
  for (const [field, bad, valid] of [
    [priority, ["", "-101", "101"], "-100"],
    [rounds, ["0", "5", "1.5"], "4"],
    [attempts, ["0", "5"], "4"],
    [timeout, ["", "241"], "240"],
  ] as const) {
    for (const value of bad) {
      await field.fill(value);
      await expect(field).toHaveAttribute("aria-invalid", "true");
      await expect(submit).toBeDisabled();
    }
    await field.fill(valid);
    await expect(submit).toBeEnabled();
  }
  await expect(dialog).toContainText("4 × (4 × 240 s + 2 s) = 3848 s");
  expect(proposals).toEqual([]);
  await submit.click();
  await expect(dialog).toContainText("Up to 3848 seconds");
  await dialog.getByText("Frozen basis and identifiers", { exact: true }).click();
  await expect(dialog.getByText(FINGERPRINT, { exact: true })).toBeVisible();
  await expect(dialog.getByText(ready.packet_sha256, { exact: true })).toBeVisible();
  expect(proposals).toEqual([
    {
      claim_id: READY,
      template: "proof",
      packet_id: PACKET,
      priority: -100,
      max_rounds: 4,
      proof_max_attempts: 4,
      proof_timeout_seconds: 240,
      budget_seconds: 3848,
    },
  ]);
  expect(approvals).toEqual([]);

  await dialog.getByRole("button", { name: "Edit proposal", exact: true }).click();
  await expect(rounds).toHaveValue("4");
  await expect(timeout).toHaveValue("240");
  await expect(attempts).toHaveValue("4");
  await expect(priority).toHaveValue("-100");
  await timeout.fill("");
  await expect(submit).toBeDisabled();
  await action.selectOption("observe");
  await expect(timeout).toHaveCount(0);
  await expect(submit).toBeEnabled();
  await priority.fill("100");
  await submit.click();
  await expect(dialog.getByText("Observe only", { exact: true })).toBeVisible();
  await dialog.getByText("Frozen basis and identifiers", { exact: true }).click();
  await expect(dialog.getByText(NEXT_FINGERPRINT, { exact: true })).toBeVisible();
  await expect(dialog.getByText(FINGERPRINT, { exact: true })).toHaveCount(0);
  expect(proposals).toHaveLength(2);
  expect(proposals[1]).toEqual({ claim_id: READY, template: "observe", packet_id: PACKET, priority: 100 });
  expect(approvals).toEqual([]);
  const reason = dialog.getByRole("textbox", { name: "Why approve this rule" });
  const approve = dialog.getByRole("button", { name: "Approve and run" });
  await reason.fill("   ");
  await expect(approve).toBeDisabled();
  await reason.fill("Observe this basis only.");
  await approve.click();
  await expect(dialog).toBeHidden();
  expect(approvals).toEqual([
    { policy_id: NEXT_POLICY, fingerprint: NEXT_FINGERPRINT, reason: "Observe this basis only." },
  ]);
});

for (const existing of ["approved", "stopped"] as const) {
  test(`an identical ${existing} proposal cannot be approved again`, async ({ page }) => {
    const { proposals, approvals } = await proposalProject(page, existing);
    await page.getByRole("button", { name: /^Watch verified evidence/ }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: "Ready claim", exact: true }).click();
    await expect(dialog.getByRole("combobox", { name: "What runs" })).toHaveValue("observe");
    expect(proposals).toEqual([]);
    await dialog.getByRole("button", { name: "Review proposal" }).click();
    await expect(dialog).toContainText(
      existing === "approved"
        ? "This rule is already approved. No second run was started."
        : "This exact rule was stopped earlier.",
    );
    await expect(dialog.getByRole("button", { name: "Approve and run" })).toHaveCount(0);
    await expect(dialog.getByRole("textbox")).toHaveCount(0);
    expect(proposals).toEqual([{ claim_id: READY, template: "observe", packet_id: PACKET, priority: 0 }]);
    await dialog.getByRole("button", { name: "Edit proposal" }).click();
    await expect(dialog.getByRole("combobox", { name: "Claim", exact: true })).toHaveValue(READY);
    expect(approvals).toEqual([]);
  });
}

async function checkAutomationLayout(page: Page) {
  expect(formatViolations(await layoutViolations(page)), "automation layout").toBe("");
  const overflow = await page
    .locator(
      ".automation-empty, .policy-card, .automation-dialog, .automation-editor, .automation-facts, .automation-scope",
    )
    .evaluateAll((elements) => elements.filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.className));
  expect(overflow, "horizontal overflow").toEqual([]);
}

for (const language of ["en", "zh-CN"]) {
  const english = language === "en";
  for (const colorScheme of ["light", "dark"] as const) {
    for (const size of [
      { width: 1440, height: 900 },
      { width: 640, height: 460 },
    ]) {
      test(`automation layout and keyboard review in ${language} at ${size.width}px in ${colorScheme}`, async ({
        page,
      }, testInfo) => {
        await page.setViewportSize(size);
        await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
        await page.addInitScript((value) => localStorage.setItem("research-multiplier-language", value), language);
        const { proposals, approvals } = await proposalProject(page);

        async function checkStage(stage: string) {
          await checkAutomationLayout(page);
          const name = `automation-${language}-${size.width}-${colorScheme}-${stage}.png`;
          const path = testInfo.outputPath(name);
          await page.screenshot({ path, animations: "disabled" });
          await testInfo.attach(name, { path, contentType: "image/png" });
        }

        await expect(page.locator(".automation-empty .automation-template strong")).toHaveText(
          english
            ? ["Reuse and reduce Lean proofs", "Watch verified evidence"]
            : ["复用与归约 Lean 证明", "跟踪已验证的证据"],
        );
        await checkStage("empty");
        const trigger = page.getByRole("button", { name: english ? "New automation" : "新建自动化", exact: true });
        await expect(trigger).toBeInViewport({ ratio: 1 });
        await expect(
          page.getByRole("button", { name: english ? "Start blank" : "从空白开始", exact: true }),
        ).toBeInViewport({ ratio: 1 });
        await trigger.press("Enter");
        const dialog = page.getByRole("dialog");
        await dialog.getByRole("button", { name: english ? "Start blank" : "从空白开始", exact: true }).press("Enter");
        const claim = dialog.getByRole("combobox", { name: english ? "Claim" : "课题", exact: true });
        const action = dialog.getByRole("combobox", { name: english ? "What runs" : "运行内容", exact: true });
        await expect(claim).toHaveValue("");
        expect(
          await claim.evaluate((el: HTMLSelectElement) => Array.from(el.options, (option) => option.value)),
        ).toEqual(["", READY, BLOCKED]);
        expect(
          await action.evaluate((el: HTMLSelectElement) => Array.from(el.options, (option) => option.value)),
        ).toEqual(["", "lean-reuse", "observe", "proof"]);
        // Native type-ahead selects the same recorded claim in both languages.
        await claim.press("r");
        await expect(claim).toHaveValue(READY);
        await action.selectOption("proof");
        await expect(dialog.getByRole("spinbutton", { name: english ? "Proof rounds" : "证明轮数" })).toHaveValue("1");
        await expect(
          dialog.getByRole("spinbutton", { name: english ? "Attempts per round" : "每轮尝试次数" }),
        ).toHaveValue("1");
        await expect(
          dialog.getByRole("spinbutton", { name: english ? "Seconds per attempt" : "每次尝试秒数" }),
        ).toHaveValue("60");
        await expect(dialog).toContainText(english ? "62 s" : "62 秒");
        await checkStage("editor");
        await dialog
          .getByRole("button", { name: english ? "Review proposal" : "检查提案", exact: true })
          .press("Enter");
        await dialog.getByText(english ? "Frozen basis and identifiers" : "冻结依据和标识", { exact: true }).click();
        const fingerprint = dialog.getByText(FINGERPRINT, { exact: true });
        await expect(fingerprint).toBeVisible();
        await fingerprint.scrollIntoViewIfNeeded();
        await checkStage("review");
        expect(proposals).toEqual([
          {
            claim_id: READY,
            template: "proof",
            packet_id: PACKET,
            priority: 0,
            max_rounds: 1,
            proof_max_attempts: 1,
            proof_timeout_seconds: 60,
            budget_seconds: 62,
          },
        ]);
        await page.keyboard.press("Escape");
        await expect(dialog).toBeHidden();
        await expect(trigger).toBeFocused();
        expect(approvals).toEqual([]);
      });
    }
  }
}

test("pausing and resuming an approved rule require a reason and the current revision", async ({ page }) => {
  let paused = false;
  let revision = 0;
  const writes: unknown[] = [];
  await page.route("**/api/progress", (route) =>
    route.fulfill({
      json: {
        policies: [
          {
            id: POLICY,
            claim_id: READY,
            claim_title: "Ready claim",
            policy_sha256: FINGERPRINT,
            approved_at: "2026-11-20T02:00:00Z",
            state: paused ? "paused" : "running",
            paused,
            pause_revision: revision,
            policy: { metric: "exact-closure", actions: [] },
          },
        ],
      },
    }),
  );
  await page.route("**/api/automation/pause", (route) => {
    writes.push(route.request().postDataJSON());
    if (writes.length === 1) return route.fulfill({ status: 409, json: { error: "automation.stale" } });
    paused = !paused;
    revision++;
    return route.fulfill({
      json: {
        ...review,
        template: "observe",
        approved: true,
        paused,
        pause_revision: revision,
        state: paused ? "paused" : "running",
      },
    });
  });
  await openAutomation(page);
  const card = page.locator(".policy-card");
  await expect(card.getByRole("button", { name: "Review and approve" })).toHaveCount(0);
  const pause = card.getByRole("button", { name: "Pause", exact: true });
  const resume = card.getByRole("button", { name: "Resume", exact: true });
  await pause.press("Enter");
  const pauseGroup = card.getByRole("group", { name: "Pause", exact: true });
  await expect(pauseGroup.getByRole("textbox")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(pauseGroup).toBeHidden();
  await expect(pause).toBeFocused();
  expect(writes).toHaveLength(0);
  await pause.click();
  const confirm = pauseGroup.getByRole("button", { name: "Pause rule", exact: true });
  await pauseGroup.getByRole("textbox").fill("   ");
  await expect(confirm).toBeDisabled();
  await pauseGroup.getByRole("textbox").fill("Pause for a manual check.");
  expect(writes).toEqual([]);
  await confirm.click();
  await expect(card.getByRole("alert")).toContainText("This rule changed. Review it again.");
  await expect(resume).toHaveCount(0);
  await confirm.click();
  await expect(resume).toBeVisible();
  await expect(card.locator(".facts > dd").first()).toHaveText("Paused");
  await page.reload();
  await resume.press("Enter");
  const resumeGroup = card.getByRole("group", { name: "Resume", exact: true });
  await expect(resumeGroup.getByRole("textbox")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(resumeGroup).toBeHidden();
  await expect(resume).toBeFocused();
  expect(writes).toHaveLength(2);
  await resume.click();
  await resumeGroup.getByRole("textbox").fill("Manual check complete.");
  await resumeGroup.getByRole("button", { name: "Resume rule", exact: true }).click();
  await expect(pause).toBeVisible();
  const first = {
    policy_id: POLICY,
    fingerprint: FINGERPRINT,
    revision: 0,
    paused: true,
    reason: "Pause for a manual check.",
  };
  expect(writes).toEqual([first, first, { ...first, revision: 1, paused: false, reason: "Manual check complete." }]);
});
