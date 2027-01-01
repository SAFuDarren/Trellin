import { Button } from "../ui/Button";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { DEFAULT_APPEARANCE, setAppearance, THEMES, useAppearance } from "../appearance";
import type { ReleaseUpdates } from "../api/releaseUpdates";
import { LANGUAGES, setLanguage, type Language } from "../i18n";
import { LeanSetupCard } from "../components/LeanSetupCard";
import { ReleaseNotesLink } from "../components/ReleaseUpdateNotice";
import { SectionLayout } from "../components/SectionLayout";
import { SourceWorkspaceBar } from "../components/SourceWorkspaceBar";
import { destinationHref } from "../shell/spaces";
import { desktopProjectLibrary } from "../workbench/desktop";
import "../styles/settings.css";

// #293: a setting changes in place. Settings never links out to another space; each thing configured
// elsewhere (model connections and runtimes in Team, automation rules in Automation) has one home.
type Setting = {
  id: string;
  label: string;
  note?: string;
  terms?: string[];
  control: ReactNode;
};

function settingHref(entry: Setting): string {
  return destinationHref("settings", entry.id);
}

function focusSetting(id: string): void {
  const heading = document.getElementById(`setting-${id}`);
  heading?.focus({ preventScroll: true });
  heading?.scrollIntoView({ block: "start" });
}

const normalize = (value: string) => value.normalize("NFKC").toLocaleLowerCase();

export function SettingsPage({
  session,
  workspace,
  sub,
  onResetLayout,
  onShowShortcuts,
  updates,
}: {
  session?: string;
  workspace?: string;
  sub: string;
  onResetLayout: () => void;
  onShowShortcuts: () => void;
  updates: ReleaseUpdates;
}) {
  const { t, i18n } = useTranslation();
  const [query, setQuery] = useState("");
  const [activeId, setActiveId] = useState(sub);
  const bodyRef = useRef<HTMLDivElement>(null);
  const suppressScrollRef = useRef(false);
  const hasUpdates = Boolean(updates.state);
  useEffect(() => setQuery(""), [sub]);
  useEffect(() => {
    if (!sub) return;
    setActiveId(sub);
    suppressScrollRef.current = true;
    let innerFrame = 0;
    const frame = requestAnimationFrame(() => {
      focusSetting(sub);
      innerFrame = requestAnimationFrame(() => {
        suppressScrollRef.current = false;
      });
    });
    return () => {
      cancelAnimationFrame(frame);
      if (innerFrame) cancelAnimationFrame(innerFrame);
      suppressScrollRef.current = false;
    };
  }, [sub, hasUpdates]);

  const desktop = desktopProjectLibrary();
  const groups: { id: string; label: string; entries: Setting[] }[] = [
    {
      id: "personal",
      label: t("settings.groups.personal"),
      entries: [
        {
          id: "language",
          label: t("settings.language"),
          note: t(desktop ? "settings.languageNoteDesktop" : "settings.languageNote"),
          terms: Object.values(LANGUAGES),
          control: (
            <div className="choices" role="group" aria-labelledby="setting-language">
              {(Object.entries(LANGUAGES) as [Language, string][]).map(([code, name]) => (
                <Button
                  unstyled
                  key={code}
                  type="button"
                  lang={code}
                  className="button"
                  aria-pressed={i18n.language === code}
                  onClick={() => void setLanguage(code)}
                >
                  {name}
                </Button>
              ))}
            </div>
          ),
        },
        {
          id: "appearance",
          label: t("settings.appearance.title"),
          terms: [
            t("settings.appearance.theme"),
            ...THEMES.map((theme) => t(`settings.appearance.${theme}`)),
            t("settings.appearance.motion"),
            t("settings.appearance.reset"),
            t("settings.appearance.keywords"),
          ],
          control: <AppearanceSettings desktop={Boolean(desktop)} />,
        },
        {
          id: "layout",
          label: t("settings.layout"),
          note: t(desktop ? "settings.layoutNoteDesktop" : "settings.layoutNote"),
          terms: [t("settings.resetLayout")],
          control: (
            <Button unstyled type="button" className="button" onClick={onResetLayout}>
              {t("settings.resetLayout")}
            </Button>
          ),
        },
        {
          id: "shortcuts",
          label: t("shortcuts.title"),
          note: t("settings.shortcutsNote"),
          control: (
            <Button unstyled type="button" className="button" aria-haspopup="dialog" onClick={onShowShortcuts}>
              {t("settings.showShortcuts")}
            </Button>
          ),
        },
      ],
    },
    {
      id: "verification",
      label: t("settings.groups.verification"),
      entries: [
        {
          id: "lean-setup",
          label: t("settings.leanSetup.title"),
          note: t("settings.leanSetup.note"),
          terms: [t("leanSetup.check"), t("leanSetup.prepare"), t("leanSetup.fetchMathlib"), "Lean", "Mathlib"],
          control: <LeanSetupCard session={session} />,
        },
      ],
    },
    ...(desktop
      ? [
          {
            // #289: tools that change where projects live. Ordinary use never needs them.
            id: "advanced",
            label: t("settings.groups.advanced"),
            entries: [
              {
                id: "open-folder",
                label: t("settings.advanced.openFolder"),
                note: t("settings.advanced.openFolderNote"),
                control: (
                  <div className="squad-stack">
                    {session && workspace && <SourceWorkspaceBar session={session} workspace={workspace} inline />}
                    <div className="choices">
                      <Button
                        unstyled
                        className="button"
                        type="button"
                        onClick={() => void desktop.act({ action: "folder" })}
                      >
                        {t("settings.advanced.openFolderAction")}
                      </Button>
                    </div>
                  </div>
                ),
              },
              {
                id: "library-location",
                label: t("settings.advanced.libraryLocation"),
                note: t("settings.advanced.libraryLocationNote"),
                control: (
                  <Button
                    unstyled
                    className="button"
                    type="button"
                    onClick={() => void desktop.act({ action: "storage" })}
                  >
                    {t("settings.advanced.libraryLocationAction")}
                  </Button>
                ),
              },
            ],
          },
        ]
      : []),
    {
      id: "about",
      label: t("settings.groups.about"),
      entries: [
        ...(hasUpdates
          ? [
              {
                id: "updates",
                label: t("settings.updates.title"),
                terms: [
                  t("settings.updates.installed", { version: updates.state?.installed_version }),
                  t("settings.updates.check"),
                  t("settings.updates.automatic"),
                  t("settings.updates.notes"),
                ],
                control: <UpdateSettings updates={updates} />,
              },
            ]
          : []),
      ],
    },
  ];
  // A group can be empty in a browser session (no updates or advanced tools there).
  const shown = groups.filter((group) => group.entries.length > 0);
  const entryIds = shown.flatMap(({ entries }) => entries.map(({ id }) => id));
  const entryKey = entryIds.join(",");
  const words = normalize(query).trim().split(/\s+/).filter(Boolean);
  const showingResults = words.length > 0;
  const currentId = entryIds.includes(activeId) ? activeId : entryIds.includes(sub) ? sub : (entryIds[0] ?? "");

  // Keep the left Settings navigation synced with normal scrolling (#276).
  useEffect(() => {
    if (showingResults) return;
    const body = bodyRef.current;
    const scroller = body?.closest<HTMLElement>("main.section-main");
    if (!scroller) return;
    const ids = entryKey ? entryKey.split(",") : [];
    if (ids.length === 0) return;

    function syncFromScroll() {
      if (suppressScrollRef.current || !scroller) return;
      const atBottom =
        scroller.scrollTop > 0 && scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight <= 2;
      if (atBottom) {
        setActiveId(ids[ids.length - 1]!);
        return;
      }
      const threshold = scroller.getBoundingClientRect().top + 96;
      let next = ids[0]!;
      for (const id of ids) {
        const heading = document.getElementById(`setting-${id}`);
        if (!heading) continue;
        if (heading.getBoundingClientRect().top <= threshold) next = id;
        else break;
      }
      setActiveId(next);
    }

    scroller.addEventListener("scroll", syncFromScroll, { passive: true });
    window.addEventListener("resize", syncFromScroll, { passive: true });
    return () => {
      scroller.removeEventListener("scroll", syncFromScroll);
      window.removeEventListener("resize", syncFromScroll);
    };
  }, [entryKey, showingResults]);

  const results = groups.flatMap(({ label, entries }) =>
    entries.flatMap((entry) => {
      const haystack = normalize([label, entry.label, entry.note, ...(entry.terms ?? [])].join(" "));
      return words.every((word) => haystack.includes(word)) ? [{ group: label, entry }] : [];
    }),
  );

  return (
    <SectionLayout
      title={t("rail.settings")}
      groups={shown.map(({ label, entries }) => ({
        name: label,
        entries: entries.map((entry) => ({
          key: entry.id,
          label: entry.label,
          href: settingHref(entry),
          current: currentId === entry.id,
        })),
      }))}
    >
      <div className="page-head settings-toolbar" role="search">
        <label className="search-field">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="10.5" cy="10.5" r="6" />
            <path d="m15 15 5 5" />
          </svg>
          <input
            type="search"
            aria-label={t("settings.search")}
            placeholder={t("settings.search")}
            value={query}
            onChange={(event) => setQuery(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key !== "Escape" || !query) return;
              event.preventDefault();
              event.stopPropagation();
              setQuery("");
            }}
          />
        </label>
      </div>
      {words.length > 0 ? (
        <div className="page-body settings">
          <p className={results.length ? "sr-only" : "page-note"} role="status">
            {results.length ? t("settings.matches", { count: results.length }) : t("settings.noMatches")}
          </p>
          {results.length > 0 && (
            <ul className="settings-results" aria-label={t("settings.results")}>
              {results.map(({ group, entry }) => (
                <li key={entry.id}>
                  <a
                    href={settingHref(entry)}
                    onClick={() => {
                      setQuery("");
                      setActiveId(entry.id);
                      if (entry.id === sub) {
                        suppressScrollRef.current = true;
                        requestAnimationFrame(() => {
                          focusSetting(entry.id);
                          requestAnimationFrame(() => {
                            suppressScrollRef.current = false;
                          });
                        });
                      }
                    }}
                  >
                    <strong>{entry.label}</strong>
                    <span>{group}</span>
                  </a>
                  {entry.id === "appearance" && entry.control}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <div ref={bodyRef} className="page-body settings">
          {shown.map(({ id, label, entries }) => (
            <section key={id} className="settings-group" aria-labelledby={`settings-group-${id}`}>
              <h2 id={`settings-group-${id}`}>{label}</h2>
              {entries.map((entry) => (
                <section key={entry.id} className="setting-item" aria-labelledby={`setting-${entry.id}`}>
                  <h3 id={`setting-${entry.id}`} tabIndex={-1}>
                    {entry.label}
                  </h3>
                  {entry.note && <p>{entry.note}</p>}
                  {entry.control}
                </section>
              ))}
            </section>
          ))}
        </div>
      )}
    </SectionLayout>
  );
}

function AppearanceSettings({ desktop }: { desktop: boolean }) {
  const { t } = useTranslation();
  const { theme, reduceMotion, unsaved } = useAppearance();
  return (
    <div className="appearance-settings">
      <div role="radiogroup" aria-labelledby="appearance-theme" className="appearance-themes">
        <span id="appearance-theme">{t("settings.appearance.theme")}</span>
        {THEMES.map((choice) => (
          <label key={choice}>
            <input
              type="radio"
              name="appearance-theme"
              value={choice}
              checked={theme === choice}
              onChange={() => setAppearance({ theme: choice })}
            />
            {t(`settings.appearance.${choice}`)}
          </label>
        ))}
      </div>
      <label>
        <input
          type="checkbox"
          checked={reduceMotion}
          aria-describedby="appearance-motion-note"
          onChange={(event) => setAppearance({ reduceMotion: event.currentTarget.checked })}
        />
        {t("settings.appearance.motion")}
      </label>
      <p id="appearance-motion-note">{t("settings.appearance.motionNote")}</p>
      <Button unstyled className="button" onClick={() => setAppearance(DEFAULT_APPEARANCE)}>
        {t("settings.appearance.reset")}
      </Button>
      {unsaved ? (
        <p role="status">{t("settings.appearance.unsaved")}</p>
      ) : (
        <p>{t(desktop ? "settings.appearance.desktop" : "settings.appearance.browser")}</p>
      )}
    </div>
  );
}

function UpdateSettings({ updates: { state, pending, error, submit } }: { updates: ReleaseUpdates }) {
  const { t, i18n } = useTranslation();
  if (!state) return null;
  const release = state.available;
  const checking = pending === "check" || pending === "auto_check";
  const status = error ? "requestFailed" : checking ? "checking" : `status.${state.status}`;
  return (
    <>
      <p>
        {state.installed_version
          ? t("settings.updates.installed", { version: state.installed_version })
          : t("settings.updates.installedUnknown")}
      </p>
      <div className="choices">
        <Button
          unstyled
          type="button"
          className="button"
          disabled={Boolean(pending)}
          onClick={() => submit({ action: "check" })}
        >
          {t("settings.updates.check")}
        </Button>
        {release && <ReleaseNotesLink url={release.url} />}
      </div>
      <label className="update-preference">
        <input
          type="checkbox"
          checked={state.automatic}
          disabled={Boolean(pending)}
          onChange={(event) => submit({ action: "automatic", enabled: event.currentTarget.checked })}
        />
        {t("settings.updates.automatic")}
      </label>
      <p>{t("settings.updates.automaticNote")}</p>
      <p role="status">{t(`settings.updates.${status}`, { version: release?.version })}</p>
      {state.last_checked_at !== null && (
        <p>
          {t("settings.updates.lastChecked", {
            time: new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" }).format(
              state.last_checked_at * 1000,
            ),
          })}
        </p>
      )}
    </>
  );
}
