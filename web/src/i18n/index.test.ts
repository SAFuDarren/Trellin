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
    const cliLeaks = entries.filter(
      ([key, value]) => key !== "session.missing" && value.includes("research-multiplier"),
    );
    expect(cliLeaks, `${locale} leaked CLI commands`).toEqual([]);

    const backendLeaks = entries.filter(([, value]) => /\bPostgreSQL\b/i.test(value) || /\b00\d{2}\b/.test(value));
    expect(backendLeaks, `${locale} leaked backend migration or database jargon`).toEqual([]);
  }
});
