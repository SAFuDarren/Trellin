import i18n, { type BackendModule } from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./en.json";

// English is the default and fallback; Simplified Chinese loads on demand (architecture decision E6).
export const LANGUAGES = { en: "English", "zh-CN": "简体中文" } as const;
export type Language = keyof typeof LANGUAGES;
const STORAGE_KEY = "research-multiplier-language";

type LocaleResource = Record<string, unknown>;

const LAZY_LOCALE_LOADERS: Partial<Record<Language, () => Promise<{ default: LocaleResource }>>> = {
  "zh-CN": () => import("./zh-CN.json"),
};

const pendingLoads = new Map<Language, Promise<LocaleResource>>();

function isLanguage(value: string): value is Language {
  return value in LANGUAGES;
}

export function initialLanguage(): Language {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved && isLanguage(saved)) return saved;
  } catch {
    // Storage can be unavailable; fall back to English.
  }
  return "en";
}

export async function loadLanguageResource(language: Language): Promise<LocaleResource> {
  if (i18n.hasResourceBundle(language, "translation")) {
    return i18n.getResourceBundle(language, "translation") as LocaleResource;
  }
  const loader = LAZY_LOCALE_LOADERS[language];
  if (!loader) return en;
  let loading = pendingLoads.get(language);
  if (!loading) {
    loading = loader().then((mod) => {
      i18n.addResourceBundle(language, "translation", mod.default, true, true);
      return mod.default;
    });
    pendingLoads.set(language, loading);
    void loading.finally(() => pendingLoads.delete(language));
  }
  return loading;
}

const lazyLocaleBackend: BackendModule = {
  type: "backend",
  init() {
    // No external configuration needed; locale chunks are served from same-origin assets.
  },
  read(language, namespace, callback) {
    if (namespace !== "translation" || !isLanguage(language)) {
      callback(null, {});
      return;
    }
    loadLanguageResource(language)
      .then((bundle) => callback(null, bundle))
      .catch((error: unknown) => callback(error instanceof Error ? error : new Error(String(error)), false));
  },
};

const startLanguage = initialLanguage();
const needsInitialAsyncLoad = startLanguage !== "en";

const initPromise: Promise<void> = i18n
  .use(lazyLocaleBackend)
  .use(initReactI18next)
  .init({
    resources: { en: { translation: en } },
    lng: startLanguage,
    fallbackLng: "en",
    ns: ["translation"],
    defaultNS: "translation",
    partialBundledLanguages: true,
    initAsync: needsInitialAsyncLoad,
    interpolation: { escapeValue: false },
    react: { useSuspense: false },
  })
  .then(() => {
    document.documentElement.lang = i18n.language;
  });

export function isI18nReadySync(): boolean {
  return !needsInitialAsyncLoad;
}

export function i18nReady(): Promise<void> {
  return initPromise;
}

let languageSequence = 0;

export async function setLanguage(language: Language): Promise<void> {
  const sequence = ++languageSequence;
  await initPromise;
  await loadLanguageResource(language);
  if (sequence !== languageSequence) return;
  await i18n.changeLanguage(language);
  if (sequence !== languageSequence) return;
  document.documentElement.lang = language;
  try {
    window.localStorage.setItem(STORAGE_KEY, language);
  } catch {
    // The choice still applies to this page.
  }
}

document.documentElement.lang = startLanguage;

export default i18n;
