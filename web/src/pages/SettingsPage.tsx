import { Button } from "../ui/Button";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { DEFAULT_APPEARANCE, DENSITIES, FONT_SIZES, setAppearance, THEMES, useAppearance } from "../appearance";
import type { ReleaseUpdates } from "../api/releaseUpdates";
import { LANGUAGES, setLanguage, type Language } from "../i18n";
import { LeanSetupCard } from "../components/LeanSetupCard";
import { ReleaseNotesLink } from "../components/ReleaseUpdateNotice";
import { SectionLayout } from "../components/SectionLayout";
import { SourceWorkspaceBar } from "../components/SourceWorkspaceBar";
import {
  buildAgentContextPreview,
  DEFAULT_CLAIM_VIEWS,
  DEFAULT_PROJECT_SETTINGS,
  ITEM_OPEN_MODES,
  NOTIFICATION_MODES,
  usePersonalSettings,
  useProjectSettings,
  type PersonalSettings,
  type ProjectSettings,
} from "../settingsStore";
import { destinationHref } from "../shell/spaces";
import {
  eventToShortcutBinding,
  formatShortcut,
  REBINDABLE_SHORTCUT_IDS,
  resetShortcuts,
  setShortcutBinding,
  useShortcuts,
  type RebindableShortcutId,
} from "../shortcuts";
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
  const personal = usePersonalSettings();
  const project = useProjectSettings(workspace);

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
            t("settings.appearance.highContrast"),
            t("settings.appearance.fontSize"),
            ...FONT_SIZES.map((size) => t(`settings.appearance.fontSizes.${size}`)),
            t("settings.appearance.density"),
            ...DENSITIES.map((density) => t(`settings.appearance.densities.${density}`)),
            t("settings.appearance.reset"),
            t("settings.appearance.keywords"),
          ],
          control: <AppearanceSettings desktop={Boolean(desktop)} />,
        },
        {
          id: "preferences",
          label: t("settings.preferences.title"),
          note: t("settings.preferences.note"),
          terms: [
            t("settings.preferences.timeZone"),
            t("settings.preferences.itemOpenMode"),
            t("settings.preferences.notifications"),
            t("settings.preferences.keywords"),
          ],
          control: <PreferencesSettings value={personal.value} unsaved={personal.unsaved} onUpdate={personal.update} />,
        },
        {
          id: "profile",
          label: t("settings.profile.title"),
          note: t("settings.profile.note"),
          terms: [
            t("settings.profile.name"),
            t("settings.profile.aboutYou"),
            t("settings.profile.includeInAgentContext"),
            t("settings.profile.keywords"),
          ],
          control: <ProfileSettings personal={personal.value} project={project.value} onUpdate={personal.update} />,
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
          terms: [
            t("settings.showShortcuts"),
            t("settings.shortcutRebind.heading"),
            t("settings.shortcutRebind.restoreDefaults"),
            t("settings.shortcutRebind.keywords"),
          ],
          control: <ShortcutsSettings onShowShortcuts={onShowShortcuts} />,
        },
      ],
    },
    {
      id: "project",
      label: t("settings.groups.project"),
      entries: [
        {
          id: "project-context",
          label: t("settings.projectContext.title"),
          note: t("settings.projectContext.note"),
          terms: [
            t("settings.projectContext.description"),
            t("settings.projectContext.claimPrefix"),
            t("settings.projectContext.sharedContext"),
            t("settings.projectContext.previewTitle"),
            t("settings.projectContext.keywords"),
          ],
          control: (
            <ProjectContextSettings
              personal={personal.value}
              project={project.value}
              unsaved={project.unsaved}
              onUpdate={project.update}
            />
          ),
        },
      ],
    },
    {
      id: "workflow",
      label: t("settings.groups.workflow"),
      entries: [
        {
          id: "workflow-defaults",
          label: t("settings.workflowDefaults.title"),
          note: t("settings.workflowDefaults.note"),
          terms: [
            t("settings.workflowDefaults.domains"),
            t("settings.workflowDefaults.defaultClaimView"),
            t("settings.workflowDefaults.reviewReason"),
            t("settings.workflowDefaults.keywords"),
          ],
          control: <WorkflowDefaultsSettings project={project.value} onUpdate={project.update} />,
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
  const { theme, reduceMotion, fontSize, density, highContrast, unsaved } = useAppearance();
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
      <label>
        <input
          type="checkbox"
          checked={highContrast}
          aria-describedby="appearance-contrast-note"
          onChange={(event) => setAppearance({ highContrast: event.currentTarget.checked })}
        />
        {t("settings.appearance.highContrast")}
      </label>
      <p id="appearance-contrast-note">{t("settings.appearance.highContrastNote")}</p>
      <div className="choices" role="group" aria-label={t("settings.appearance.fontSize")}>
        <span className="settings-field-label">{t("settings.appearance.fontSize")}</span>
        {FONT_SIZES.map((choice) => (
          <Button
            unstyled
            key={choice}
            type="button"
            className="button"
            aria-pressed={fontSize === choice}
            onClick={() => setAppearance({ fontSize: choice })}
          >
            {t(`settings.appearance.fontSizes.${choice}`)}
          </Button>
        ))}
      </div>
      <div className="choices" role="group" aria-label={t("settings.appearance.density")}>
        <span className="settings-field-label">{t("settings.appearance.density")}</span>
        {DENSITIES.map((choice) => (
          <Button
            unstyled
            key={choice}
            type="button"
            className="button"
            aria-pressed={density === choice}
            onClick={() => setAppearance({ density: choice })}
          >
            {t(`settings.appearance.densities.${choice}`)}
          </Button>
        ))}
      </div>
      <Button unstyled type="button" className="button" onClick={() => setAppearance(DEFAULT_APPEARANCE)}>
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

function PreferencesSettings({
  value,
  unsaved,
  onUpdate,
}: {
  value: PersonalSettings;
  unsaved: boolean;
  onUpdate: (patch: Partial<PersonalSettings>) => void;
}) {
  const { t } = useTranslation();
  const systemZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  return (
    <div className="settings-stack">
      <div className="settings-field">
        <label className="settings-field-label" htmlFor="settings-timezone">
          {t("settings.preferences.timeZone")}
        </label>
        <div className="settings-inline-row">
          <input
            id="settings-timezone"
            type="text"
            className="settings-input"
            value={value.timeZone}
            placeholder={t("settings.preferences.timeZonePlaceholder", { zone: systemZone })}
            onChange={(event) => onUpdate({ timeZone: event.currentTarget.value })}
          />
          <Button unstyled type="button" className="button" onClick={() => onUpdate({ timeZone: "" })}>
            {t("settings.preferences.useSystemTimeZone")}
          </Button>
        </div>
      </div>
      <div className="choices" role="group" aria-label={t("settings.preferences.itemOpenMode")}>
        <span className="settings-field-label">{t("settings.preferences.itemOpenMode")}</span>
        {ITEM_OPEN_MODES.map((mode) => (
          <Button
            unstyled
            key={mode}
            type="button"
            className="button"
            aria-pressed={value.itemOpenMode === mode}
            onClick={() => onUpdate({ itemOpenMode: mode })}
          >
            {t(`settings.preferences.openModes.${mode}`)}
          </Button>
        ))}
      </div>
      <div className="choices" role="group" aria-label={t("settings.preferences.notifications")}>
        <span className="settings-field-label">{t("settings.preferences.notifications")}</span>
        {NOTIFICATION_MODES.map((mode) => (
          <Button
            unstyled
            key={mode}
            type="button"
            className="button"
            aria-pressed={value.notificationMode === mode}
            onClick={() => onUpdate({ notificationMode: mode })}
          >
            {t(`settings.preferences.notificationModes.${mode}`)}
          </Button>
        ))}
      </div>
      {unsaved && (
        <p className="settings-status-note" role="status">
          {t("settings.preferences.unsaved")}
        </p>
      )}
    </div>
  );
}

function AgentContextPreviewPanel({ personal, project }: { personal: PersonalSettings; project: ProjectSettings }) {
  const { t } = useTranslation();
  const preview = buildAgentContextPreview(personal, project);
  return (
    <div className="settings-context-preview" role="region" aria-label={t("settings.projectContext.previewTitle")}>
      <p>{t("settings.projectContext.previewLocalNote")}</p>
      {preview.hasDisclosure ? (
        <>
          <p>{t("settings.projectContext.previewDisclosedNote")}</p>
          <pre className="settings-context-payload">{preview.payloadText}</pre>
        </>
      ) : (
        <p>{t("settings.projectContext.previewEmpty")}</p>
      )}
    </div>
  );
}

function ProfileSettings({
  personal,
  project,
  onUpdate,
}: {
  personal: PersonalSettings;
  project: ProjectSettings;
  onUpdate: (patch: Partial<PersonalSettings>) => void;
}) {
  const { t } = useTranslation();
  const [previewOpen, setPreviewOpen] = useState(false);
  return (
    <div className="settings-stack">
      <div className="settings-field">
        <label className="settings-field-label" htmlFor="settings-researcher-name">
          {t("settings.profile.name")}
        </label>
        <input
          id="settings-researcher-name"
          type="text"
          className="settings-input"
          value={personal.researcherName}
          placeholder={t("settings.profile.namePlaceholder")}
          onChange={(event) => onUpdate({ researcherName: event.currentTarget.value })}
        />
      </div>
      <div className="settings-field">
        <label className="settings-field-label" htmlFor="settings-about-you">
          {t("settings.profile.aboutYou")}
        </label>
        <textarea
          id="settings-about-you"
          className="settings-textarea"
          value={personal.aboutYou}
          placeholder={t("settings.profile.aboutYouPlaceholder")}
          onChange={(event) => onUpdate({ aboutYou: event.currentTarget.value })}
        />
      </div>
      <label className="settings-checkbox">
        <input
          type="checkbox"
          checked={personal.includePersonalContext}
          onChange={(event) => onUpdate({ includePersonalContext: event.currentTarget.checked })}
        />
        {t("settings.profile.includeInAgentContext")}
      </label>
      <span className="settings-disclosure-tag">
        {t(personal.includePersonalContext ? "settings.profile.disclosureBadge" : "settings.profile.localOnlyBadge")}
      </span>
      <Button
        unstyled
        type="button"
        className="button"
        aria-expanded={previewOpen}
        onClick={() => setPreviewOpen((open) => !open)}
      >
        {t(previewOpen ? "settings.profile.hidePreview" : "settings.profile.previewAction")}
      </Button>
      {previewOpen && <AgentContextPreviewPanel personal={personal} project={project} />}
    </div>
  );
}

function ShortcutsSettings({ onShowShortcuts }: { onShowShortcuts: () => void }) {
  const { t } = useTranslation();
  const { bindings, unsaved } = useShortcuts();
  const [recordingId, setRecordingId] = useState<RebindableShortcutId | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  useEffect(() => {
    if (!recordingId) return;
    const activeId = recordingId;
    function capture(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setRecordingId(null);
        setFeedback(null);
        return;
      }
      if (event.key === "Meta" || event.key === "Control" || event.key === "Alt" || event.key === "Shift") {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      const binding = eventToShortcutBinding(event);
      if (!binding) {
        setFeedback(t("settings.shortcutRebind.invalid"));
        return;
      }
      const result = setShortcutBinding(activeId, binding);
      if (!result.ok) {
        setFeedback(
          result.error === "conflict" && result.conflictId
            ? t("settings.shortcutRebind.conflict", {
                action: t(`settings.shortcutRebind.actions.${result.conflictId}`),
              })
            : t("settings.shortcutRebind.invalid"),
        );
        return;
      }
      setRecordingId(null);
      setFeedback(null);
    }
    window.addEventListener("keydown", capture, true);
    return () => window.removeEventListener("keydown", capture, true);
  }, [recordingId, t]);

  return (
    <div className="settings-stack">
      <div className="choices">
        <Button unstyled type="button" className="button" aria-haspopup="dialog" onClick={onShowShortcuts}>
          {t("settings.showShortcuts")}
        </Button>
        <Button
          unstyled
          type="button"
          className="button"
          onClick={() => {
            resetShortcuts();
            setRecordingId(null);
            setFeedback(null);
          }}
        >
          {t("settings.shortcutRebind.restoreDefaults")}
        </Button>
      </div>
      <p>{t("settings.shortcutRebind.scope")}</p>
      <div className="shortcut-rebind-list" role="group" aria-label={t("settings.shortcutRebind.heading")}>
        {REBINDABLE_SHORTCUT_IDS.map((id) => {
          const isRecording = recordingId === id;
          const actionLabel = t(`settings.shortcutRebind.actions.${id}`);
          return (
            <div key={id} className="shortcut-rebind-row">
              <span>{actionLabel}</span>
              <span className="shortcut-rebind-controls">
                <kbd className="shortcut-rebind-key">{formatShortcut(bindings[id])}</kbd>
                <Button
                  unstyled
                  type="button"
                  className="button"
                  aria-label={`${t("settings.shortcutRebind.rebind")} ${actionLabel}`}
                  aria-pressed={isRecording}
                  onClick={() => {
                    setFeedback(null);
                    setRecordingId(isRecording ? null : id);
                  }}
                >
                  {t(isRecording ? "settings.shortcutRebind.recording" : "settings.shortcutRebind.rebind")}
                </Button>
              </span>
            </div>
          );
        })}
      </div>
      {feedback && (
        <p className="settings-status-note" role="status">
          {feedback}
        </p>
      )}
      {unsaved && (
        <p className="settings-status-note" role="status">
          {t("settings.shortcutRebind.unsaved")}
        </p>
      )}
    </div>
  );
}

function ProjectContextSettings({
  personal,
  project,
  unsaved,
  onUpdate,
}: {
  personal: PersonalSettings;
  project: ProjectSettings;
  unsaved: boolean;
  onUpdate: (patch: Partial<ProjectSettings>) => void;
}) {
  const { t } = useTranslation();
  const [previewOpen, setPreviewOpen] = useState(false);
  return (
    <div className="settings-stack">
      <div className="settings-field">
        <label className="settings-field-label" htmlFor="settings-project-description">
          {t("settings.projectContext.description")}
        </label>
        <textarea
          id="settings-project-description"
          className="settings-textarea"
          value={project.description}
          placeholder={t("settings.projectContext.descriptionPlaceholder")}
          onChange={(event) => onUpdate({ description: event.currentTarget.value })}
        />
      </div>
      <div className="settings-field">
        <label className="settings-field-label" htmlFor="settings-claim-prefix">
          {t("settings.projectContext.claimPrefix")}
        </label>
        <input
          id="settings-claim-prefix"
          type="text"
          className="settings-input"
          value={project.claimPrefix}
          maxLength={8}
          aria-describedby="settings-claim-prefix-hint"
          onChange={(event) => onUpdate({ claimPrefix: event.currentTarget.value.toUpperCase() })}
        />
        <p id="settings-claim-prefix-hint">{t("settings.projectContext.claimPrefixHint")}</p>
      </div>
      <div className="settings-field">
        <label className="settings-field-label" htmlFor="settings-shared-context">
          {t("settings.projectContext.sharedContext")}
        </label>
        <textarea
          id="settings-shared-context"
          className="settings-textarea"
          value={project.sharedAgentContext}
          placeholder={t("settings.projectContext.sharedContextPlaceholder")}
          onChange={(event) => onUpdate({ sharedAgentContext: event.currentTarget.value })}
        />
      </div>
      <label className="settings-checkbox">
        <input
          type="checkbox"
          checked={project.includeProjectContext}
          onChange={(event) => onUpdate({ includeProjectContext: event.currentTarget.checked })}
        />
        {t("settings.projectContext.includeInAgentContext")}
      </label>
      <Button
        unstyled
        type="button"
        className="button"
        aria-expanded={previewOpen}
        onClick={() => setPreviewOpen((open) => !open)}
      >
        {t(previewOpen ? "settings.projectContext.hidePreview" : "settings.projectContext.previewButton")}
      </Button>
      {previewOpen && <AgentContextPreviewPanel personal={personal} project={project} />}
      {unsaved && (
        <p className="settings-status-note" role="status">
          {t("settings.projectContext.unsaved")}
        </p>
      )}
    </div>
  );
}

function WorkflowDefaultsSettings({
  project,
  onUpdate,
}: {
  project: ProjectSettings;
  onUpdate: (patch: Partial<ProjectSettings>) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="settings-stack">
      <div className="settings-field">
        <label className="settings-field-label" htmlFor="settings-workflow-domains">
          {t("settings.workflowDefaults.domains")}
        </label>
        <input
          id="settings-workflow-domains"
          type="text"
          className="settings-input"
          value={project.domainsList}
          placeholder={t("settings.workflowDefaults.domainsPlaceholder")}
          onChange={(event) => onUpdate({ domainsList: event.currentTarget.value })}
        />
      </div>
      <div className="choices" role="group" aria-label={t("settings.workflowDefaults.defaultClaimView")}>
        <span className="settings-field-label">{t("settings.workflowDefaults.defaultClaimView")}</span>
        {DEFAULT_CLAIM_VIEWS.map((view) => (
          <Button
            unstyled
            key={view}
            type="button"
            className="button"
            aria-pressed={project.defaultClaimView === view}
            onClick={() => onUpdate({ defaultClaimView: view })}
          >
            {t(`settings.workflowDefaults.claimViews.${view}`)}
          </Button>
        ))}
      </div>
      <div className="settings-field">
        <label className="settings-field-label" htmlFor="settings-review-reason">
          {t("settings.workflowDefaults.reviewReason")}
        </label>
        <input
          id="settings-review-reason"
          type="text"
          className="settings-input"
          value={project.reviewDefaultReason}
          placeholder={t("settings.workflowDefaults.reviewReasonPlaceholder")}
          onChange={(event) => onUpdate({ reviewDefaultReason: event.currentTarget.value })}
        />
      </div>
      <Button
        unstyled
        type="button"
        className="button"
        onClick={() =>
          onUpdate({
            domainsList: DEFAULT_PROJECT_SETTINGS.domainsList,
            defaultClaimView: DEFAULT_PROJECT_SETTINGS.defaultClaimView,
            reviewDefaultReason: DEFAULT_PROJECT_SETTINGS.reviewDefaultReason,
          })
        }
      >
        {t("settings.workflowDefaults.reset")}
      </Button>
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
