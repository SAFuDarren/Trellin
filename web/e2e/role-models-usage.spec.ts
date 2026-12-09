// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";
import { clickInspectorAction, FIXTURE_CLAIM_TITLE, mapClaim } from "./project-map";

const PLANNER_ID = "11111111-1111-4111-8111-111111111111";
const PROVER_ID = "22222222-2222-4222-8222-222222222222";

const CONNECTIONS = [
  {
    id: PLANNER_ID,
    provider: "anthropic",
    model: "claude-planner",
    label: "Planner Claude",
    status: "connected",
    fingerprint: "a".repeat(64),
  },
  {
    id: PROVER_ID,
    provider: "openai",
    model: "gpt-prover",
    label: "Prover GPT",
    status: "connected",
    fingerprint: "b".repeat(64),
  },
];

const RECORDED_USAGE = {
  contract_sha256: "c".repeat(64),
  total: {
    recorded_attempts: 3,
    model_identity: { reported: 3, requested_fallback: 0, unknown: 0 },
    input_tokens: { reported_total: 900, reported_attempts: 3, unknown_attempts: 0 },
    output_tokens: { reported_total: 320, reported_attempts: 3, unknown_attempts: 0 },
    cost_usd: { reported_total: "0.0150", reported_attempts: 2, unknown_attempts: 1 },
  },
  proving: {
    recorded_attempts: 2,
    model_identity: { reported: 2, requested_fallback: 0, unknown: 0 },
    input_tokens: { reported_total: 600, reported_attempts: 2, unknown_attempts: 0 },
    output_tokens: { reported_total: 220, reported_attempts: 2, unknown_attempts: 0 },
    cost_usd: { reported_total: "0.0150", reported_attempts: 2, unknown_attempts: 0 },
  },
  other_roles: {
    plan: {
      recorded_attempts: 1,
      model_identity: { reported: 1, requested_fallback: 0, unknown: 0 },
      input_tokens: { reported_total: 300, reported_attempts: 1, unknown_attempts: 0 },
      output_tokens: { reported_total: 100, reported_attempts: 1, unknown_attempts: 0 },
      cost_usd: { reported_total: null, reported_attempts: 0, unknown_attempts: 1 },
    },
  },
};

for (const locale of ["en", "zh-CN"] as const) {
  test(`sets per-role models and shows claim calls and cost matching recorded attempts (${locale})`, async ({
    page,
  }) => {
    const savedState = {
      roles: { planning: null as string | null, proving: null as string | null, checking: null as string | null },
      revision: 0,
      authorized_connections: [] as string[],
    };

    await page.addInitScript((lang) => {
      localStorage.setItem("research-multiplier-language", lang);
    }, locale);

    await page.route("**/api/model-connections", (route) => route.fulfill({ json: { connections: CONNECTIONS } }));
    await page.route("**/api/role-models", async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON();
        savedState.roles = body.roles;
        savedState.revision += 1;
        return route.fulfill({ json: savedState });
      }
      return route.fulfill({ json: savedState });
    });
    await page.route("**/api/proof-task?*", async (route) => {
      const response = await route.fetch();
      const data = await response.json();
      await route.fulfill({ json: { ...data, recorded_model_usage: RECORDED_USAGE } });
    });

    await page.goto("/#session=fixture");
    await page
      .locator("nav.rail")
      .getByRole("link", { name: locale === "zh-CN" ? /^自动化/ : /^Automation/ })
      .click();

    const heading = page.getByRole("heading", {
      name: locale === "zh-CN" ? "按角色选择模型" : "Models by role",
      exact: true,
    });
    await expect(heading).toBeVisible();

    await page.locator("#role-model-planning").selectOption(PLANNER_ID);
    await page.locator("#role-model-proving").selectOption(PROVER_ID);
    await page.locator(".role-models-card input[type='checkbox']").check();
    await page
      .locator(".role-models-card")
      .getByRole("button", { name: locale === "zh-CN" ? "保存角色模型" : "Save role models" })
      .click();
    await expect(page.locator(".role-models-card").getByRole("status")).toBeVisible();
    expect(savedState.roles).toEqual({ planning: PLANNER_ID, proving: PROVER_ID, checking: null });

    // Open the fixture claim's Proof task pane and verify total + per-role calls and cost.
    await page
      .locator("nav.rail")
      .getByRole("link", { name: locale === "zh-CN" ? /^主页/ : /^Home/ })
      .click();
    await mapClaim(page, FIXTURE_CLAIM_TITLE).click();
    await clickInspectorAction(page, locale === "zh-CN" ? "证明任务" : "Proof task");

    const usageSection = page.locator(".recorded-model-usage");
    await expect(usageSection).toBeVisible();
    if (locale === "zh-CN") {
      await expect(usageSection).toContainText("模型调用与费用");
      await expect(usageSection).toContainText("总计 · 3 次调用 · $0.0150 美元（3 次调用中 2 次上报费用）");
      await expect(usageSection).toContainText("证明 · 2 次调用 · $0.0150 美元");
      await expect(usageSection).toContainText("规划 · 1 次调用 · 仅计调用（未上报费用）");
    } else {
      await expect(usageSection).toContainText("Model calls and cost");
      await expect(usageSection).toContainText("Total · 3 calls · $0.0150 USD (2 of 3 calls reported cost)");
      await expect(usageSection).toContainText("Proving · 2 calls · $0.0150 USD");
      await expect(usageSection).toContainText("Planning · 1 call · calls only (no cost reported)");
    }
  });
}
