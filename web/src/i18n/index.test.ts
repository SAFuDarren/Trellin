import { afterEach, expect, it } from "vitest";
import i18n, { i18nReady, setLanguage } from "./index";

afterEach(async () => {
  await setLanguage("en");
});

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
