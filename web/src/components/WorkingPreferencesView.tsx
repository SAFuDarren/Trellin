// SPDX-License-Identifier: Apache-2.0
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  PREFERENCE_CATEGORIES,
  useWorkingPreferenceActions,
  useWorkingPreferences,
  type PreferenceCategory,
  type PreferenceScope,
  type WorkingPreference,
} from "../api/workingPreferences";
import { destinationHref } from "../shell/spaces";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { Field } from "../ui/Field";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { Tabs } from "../ui/Tabs";
import { timeText } from "../workbench/text";
import { TechnicalDetails } from "./TechnicalDetails";
import "../styles/working-preferences.css";

type FilterTab = "all" | "explicit" | "inferred" | "project" | "global";

type EditorDraft = {
  id?: string;
  revision: number;
  title: string;
  instruction: string;
  scope: PreferenceScope;
  category: PreferenceCategory;
  kind: "explicit" | "inferred";
  promote?: boolean;
};

function emptyDraft(): EditorDraft {
  return {
    revision: 0,
    title: "",
    instruction: "",
    scope: "project",
    category: "workflow",
    kind: "explicit",
  };
}

function draftFromPreference(pref: WorkingPreference): EditorDraft {
  return {
    id: pref.id,
    revision: pref.revision,
    title: pref.title,
    instruction: pref.instruction,
    scope: pref.scope,
    category: pref.category,
    kind: pref.kind,
  };
}

export function WorkingPreferencesView({ session }: { session: string }) {
  const { t, i18n } = useTranslation();
  const query = useWorkingPreferences(session);
  const actions = useWorkingPreferenceActions(session);
  const [tab, setTab] = useState<FilterTab>("all");
  const [draft, setDraft] = useState<EditorDraft | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const preferences = useMemo(() => query.data?.preferences ?? [], [query.data?.preferences]);
  const learningEnabled = query.data?.learning_enabled ?? true;

  const filtered = useMemo(() => {
    return preferences.filter((pref) => {
      if (tab === "explicit") return pref.kind === "explicit";
      if (tab === "inferred") return pref.kind === "inferred";
      if (tab === "project") return pref.scope === "project";
      if (tab === "global") return pref.scope === "global";
      return true;
    });
  }, [preferences, tab]);

  async function handleSave(event: React.FormEvent) {
    event.preventDefault();
    if (!draft) return;
    const title = draft.title.trim();
    const instruction = draft.instruction.trim();
    if (!title) {
      setFormError(t("workingPreferences.errors.titleRequired"));
      return;
    }
    if (!instruction) {
      setFormError(t("workingPreferences.errors.instructionRequired"));
      return;
    }
    setFormError(null);
    setNotice(null);
    try {
      await actions.save.mutateAsync({
        ...(draft.id ? { id: draft.id } : {}),
        revision: draft.revision,
        scope: draft.scope,
        category: draft.category,
        kind: draft.kind,
        title,
        instruction,
        promote: draft.promote,
      });
      setDraft(null);
      setNotice(t("workingPreferences.notices.saved"));
    } catch {
      setFormError(t("workingPreferences.errors.saveFailed"));
    }
  }

  async function handlePromote(pref: WorkingPreference) {
    setNotice(null);
    try {
      await actions.save.mutateAsync({
        id: pref.id,
        revision: pref.revision,
        scope: pref.scope,
        category: pref.category,
        title: pref.title,
        instruction: pref.instruction,
        enabled: pref.enabled,
        promote: true,
      });
      setNotice(t("workingPreferences.notices.promoted"));
    } catch {
      setNotice(t("workingPreferences.errors.saveFailed"));
    }
  }

  async function handleScan() {
    setNotice(null);
    try {
      const result = await actions.extract.mutateAsync();
      setNotice(
        result.learned.length > 0
          ? t("workingPreferences.notices.extracted", { count: result.learned.length })
          : t("workingPreferences.notices.noneExtracted"),
      );
    } catch {
      setNotice(t("workingPreferences.errors.extractFailed"));
    }
  }

  const tabs = [
    { id: "all", label: t("workingPreferences.tabs.all") },
    { id: "explicit", label: t("workingPreferences.tabs.explicit") },
    { id: "inferred", label: t("workingPreferences.tabs.inferred") },
    { id: "project", label: t("workingPreferences.tabs.project") },
    { id: "global", label: t("workingPreferences.tabs.global") },
  ];

  return (
    <div className="page-body prefs-shell">
      <div className="prefs-bar">
        <div className="prefs-bar-info">
          <span className="prefs-bar-title">{t("workingPreferences.learning.title")}</span>
          <p className="prefs-bar-hint">{t("workingPreferences.learning.hint")}</p>
        </div>
        <div className="prefs-bar-actions">
          <Button
            size="compact"
            aria-pressed={learningEnabled}
            loading={actions.setLearning.isPending}
            onClick={() => void actions.setLearning.mutateAsync(!learningEnabled)}
          >
            {learningEnabled ? t("workingPreferences.learning.enabled") : t("workingPreferences.learning.disabled")}
          </Button>
          <Button
            size="compact"
            disabled={!learningEnabled}
            loading={actions.extract.isPending}
            onClick={() => void handleScan()}
          >
            {t("workingPreferences.learning.scan")}
          </Button>
          <Button
            size="compact"
            variant="primary"
            onClick={() => {
              setFormError(null);
              setDraft(emptyDraft());
            }}
          >
            {t("workingPreferences.actions.add")}
          </Button>
        </div>
      </div>

      {notice && (
        <p className="prefs-notice" role="status">
          {notice}
        </p>
      )}

      {draft && (
        <form className="prefs-editor" onSubmit={(event) => void handleSave(event)}>
          <h3>{draft.id ? t("workingPreferences.editor.editTitle") : t("workingPreferences.editor.newTitle")}</h3>
          <Field label={t("workingPreferences.editor.titleLabel")} hint={t("workingPreferences.editor.titleHint")}>
            {(props) => (
              <input
                {...props}
                type="text"
                maxLength={120}
                placeholder={t("workingPreferences.editor.titlePlaceholder")}
                value={draft.title}
                onChange={(event) => {
                  setDraft({ ...draft, title: event.target.value });
                  setFormError(null);
                }}
              />
            )}
          </Field>
          <Field
            label={t("workingPreferences.editor.instructionLabel")}
            hint={t("workingPreferences.editor.instructionHint")}
          >
            {(props) => (
              <textarea
                {...props}
                rows={3}
                maxLength={1000}
                placeholder={t("workingPreferences.editor.instructionPlaceholder")}
                value={draft.instruction}
                onChange={(event) => {
                  setDraft({ ...draft, instruction: event.target.value });
                  setFormError(null);
                }}
              />
            )}
          </Field>
          <div className="prefs-choice-row" role="group" aria-label={t("workingPreferences.editor.scopeLabel")}>
            <span className="prefs-choice-label">{t("workingPreferences.editor.scopeLabel")}</span>
            {(["project", "global"] as const).map((scope) => (
              <Button
                key={scope}
                size="compact"
                aria-pressed={draft.scope === scope}
                onClick={() => setDraft({ ...draft, scope })}
              >
                {t(`workingPreferences.scopes.${scope}`)}
              </Button>
            ))}
          </div>
          <div className="prefs-choice-row" role="group" aria-label={t("workingPreferences.editor.categoryLabel")}>
            <span className="prefs-choice-label">{t("workingPreferences.editor.categoryLabel")}</span>
            {PREFERENCE_CATEGORIES.map((category) => (
              <Button
                key={category}
                size="compact"
                aria-pressed={draft.category === category}
                onClick={() => setDraft({ ...draft, category })}
              >
                {t(`workingPreferences.categories.${category}`)}
              </Button>
            ))}
          </div>
          {formError && (
            <p className="prefs-error" role="alert">
              {formError}
            </p>
          )}
          <div className="prefs-bar-actions">
            <Button type="submit" variant="primary" loading={actions.save.isPending}>
              {t("workingPreferences.actions.save")}
            </Button>
            <Button variant="ghost" onClick={() => setDraft(null)}>
              {t("common.cancel")}
            </Button>
          </div>
        </form>
      )}

      <div className="prefs-toolbar">
        <Tabs
          label={t("workingPreferences.tabs.label")}
          items={tabs}
          value={tab}
          onChange={(id) => setTab(id as FilterTab)}
        />
        <Badge tone="neutral">{t("workingPreferences.precedenceBadge")}</Badge>
      </div>

      {query.isPending ? (
        <LoadingRegion label={t("workingPreferences.loading")}>
          <PlaceholderBar variant="block" height="84px" />
          <PlaceholderBar variant="block" height="84px" />
        </LoadingRegion>
      ) : query.isError ? (
        <LoadError
          message={t("workingPreferences.errors.loadFailed")}
          onRetry={() => void query.refetch()}
          retrying={query.isFetching}
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          title={t(
            preferences.length === 0 ? "workingPreferences.empty.title" : "workingPreferences.empty.filteredTitle",
          )}
          reason={t(
            preferences.length === 0 ? "workingPreferences.empty.reason" : "workingPreferences.empty.filteredReason",
          )}
          action={
            preferences.length === 0
              ? {
                  label: t("workingPreferences.actions.add"),
                  onClick: () => setDraft(emptyDraft()),
                }
              : {
                  label: t("workingPreferences.tabs.all"),
                  onClick: () => setTab("all"),
                }
          }
        />
      ) : (
        <ul className="prefs-list">
          {filtered.map((pref) => (
            <li
              key={pref.id}
              className="prefs-card"
              data-kind={pref.kind}
              data-enabled={pref.enabled ? "true" : "false"}
            >
              <div className="prefs-card-head">
                <div className="prefs-card-title-block">
                  <div className="prefs-badges">
                    <Badge tone={pref.kind === "explicit" ? "accent" : "review"}>
                      {t(`workingPreferences.kinds.${pref.kind}`)}
                    </Badge>
                    <Badge tone="neutral">{t(`workingPreferences.scopes.${pref.scope}`)}</Badge>
                    <Badge tone="neutral">{t(`workingPreferences.categories.${pref.category}`)}</Badge>
                    {!pref.enabled && <Badge tone="neutral">{t("workingPreferences.states.disabled")}</Badge>}
                  </div>
                  <h3 className="prefs-card-title">{pref.title}</h3>
                </div>
                <div className="prefs-card-actions">
                  <Button
                    size="compact"
                    aria-pressed={pref.enabled}
                    onClick={() => void actions.toggle.mutateAsync({ id: pref.id, enabled: !pref.enabled })}
                  >
                    {pref.enabled ? t("workingPreferences.actions.disable") : t("workingPreferences.actions.enable")}
                  </Button>
                  {pref.kind === "inferred" && (
                    <Button size="compact" onClick={() => void handlePromote(pref)}>
                      {t("workingPreferences.actions.confirmExplicit")}
                    </Button>
                  )}
                  <Button
                    size="compact"
                    onClick={() => {
                      setFormError(null);
                      setDraft(draftFromPreference(pref));
                    }}
                  >
                    {t("workingPreferences.actions.edit")}
                  </Button>
                  <Button size="compact" variant="danger" onClick={() => void actions.remove.mutateAsync(pref.id)}>
                    {t("workingPreferences.actions.delete")}
                  </Button>
                </div>
              </div>

              <p className="prefs-instruction">{pref.instruction}</p>

              <TechnicalDetails summary={t("workingPreferences.provenance.summary")}>
                <dl className="prefs-meta-dl">
                  <dt>{t("workingPreferences.provenance.source")}</dt>
                  <dd>
                    {pref.source_thread_id ? (
                      <a href={destinationHref("chat", pref.source_thread_id)}>
                        {pref.source_thread_title || t("workingPreferences.provenance.openConversation")}
                      </a>
                    ) : (
                      t(`workingPreferences.sources.${pref.source_type}`)
                    )}
                  </dd>
                  {pref.source_excerpt && (
                    <>
                      <dt>{t("workingPreferences.provenance.excerpt")}</dt>
                      <dd>{pref.source_excerpt}</dd>
                    </>
                  )}
                  <dt>{t("workingPreferences.provenance.recordedAt")}</dt>
                  <dd>{timeText(i18n.language, pref.created_at, true)}</dd>
                  <dt>{t("workingPreferences.provenance.updatedAt")}</dt>
                  <dd>{timeText(i18n.language, pref.updated_at, true)}</dd>
                </dl>
              </TechnicalDetails>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
