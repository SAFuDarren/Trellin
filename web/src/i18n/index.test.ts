import { afterEach, expect, it } from "vitest";
import en from "./en.json";
import zhCN from "./zh-CN.json";
import i18n, { i18nReady, setLanguage } from "./index";

afterEach(async () => {
  await setLanguage("en");
});

function collectStrings(node: unknown, prefix = ""): [string, string][] {
  if (typeof node === "string") return [[prefix, node]];
  if (!node || typeof node !== "object") return [];
  return Object.entries(node).flatMap(([key, value]) => collectStrings(value, prefix ? `${prefix}.${key}` : key));
}

it("loads the active locale on demand and switches cleanly between English and Simplified Chinese", async () => {
  await i18nReady();
  expect(i18n.language).toBe("en");
  expect(i18n.hasResourceBundle("en", "translation")).toBe(true);
  expect(i18n.hasResourceBundle("zh-CN", "translation")).toBe(false);
  expect(i18n.t("rail.settings")).toBe("Settings");
  expect(document.documentElement.lang).toBe("en");

  await setLanguage("zh-CN");
  expect(i18n.language).toBe("zh-CN");
  expect(i18n.hasResourceBundle("zh-CN", "translation")).toBe(true);
  expect(i18n.t("rail.settings")).toBe("设置");
  expect(document.documentElement.lang).toBe("zh-CN");

  await setLanguage("en");
  expect(i18n.language).toBe("en");
  expect(i18n.t("rail.settings")).toBe("Settings");
  expect(document.documentElement.lang).toBe("en");
});

it("keeps CLI commands, migration numbers, and PostgreSQL jargon out of user-facing catalogs", () => {
  for (const [locale, catalog] of [
    ["en", en],
    ["zh-CN", zhCN],
  ] as const) {
    const entries = collectStrings(catalog);
    const cliLeaks = entries.filter(([, value]) =>
      /research-multiplier|\belan toolchain install\b|\bworker\b|工作进程/i.test(value),
    );
    expect(cliLeaks, `${locale} leaked CLI commands`).toEqual([]);

    const backendLeaks = entries.filter(([, value]) => /\bPostgreSQL\b/i.test(value) || /\b00\d{2}\b/.test(value));
    expect(backendLeaks, `${locale} leaked backend migration or database jargon`).toEqual([]);
  }
});

it("uses the same researcher terms in the map, Team, Chats and review", () => {
  for (const [catalog, claim, goal, agents, task, review, evidence] of [
    [en, "Claim", "Goal", "Agents", "Task", "Review", "Evidence"],
    [zhCN, "课题", "目标", "Agent", "任务", "审阅", "证据"],
  ] as const) {
    expect([catalog.team.claim, catalog.researchIssueBoard.claim, catalog.automation.fields.claim]).toEqual([
      claim,
      claim,
      claim,
    ]);
    expect(catalog.kind.goal).toBe(goal);
    expect(catalog.team.targets.goal).toBe(goal.toLowerCase());
    expect(catalog.team.pages.agents).toBe(agents);
    expect(catalog.employeeChats.employees).toBe(agents);
    expect(catalog.employeeChats.search).toContain(agents);
    expect(catalog.teamAgents.search).toContain(agents);
    expect(catalog.activityKind.task).toBe(task);
    expect(catalog.rail.review).toBe(review);
    expect(catalog.claimReader.trust).toBe(evidence);
    const retired = collectStrings(catalog).filter(([, value]) =>
      /\bemployees?\b|员工|原命题|智能体|工作空间|Work 要约|Team → Runtimes|团队 → 运行环境|open in workbench/i.test(
        value,
      ),
    );
    expect(retired).toEqual([]);
  }
});

it("keeps the project and workspace distinct from an individual claim", () => {
  const zh = new Map(collectStrings(zhCN));
  const confused = collectStrings(en).filter(
    ([key, value]) =>
      /\b(project|database|workspace)\b/i.test(value) && !/\bclaims?\b/i.test(value) && zh.get(key)?.includes("课题"),
  );
  expect(confused).toEqual([]);
  expect(zhCN.errors["intake.project_budget_exhausted"]).toContain("项目");
  expect(zhCN.settings.advanced.openFolder).toContain("项目");
  expect(zhCN.errors["review.not_found"]).toContain("工作区");
});
