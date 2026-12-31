// SPDX-License-Identifier: Apache-2.0
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  useTeamSkillActions,
  useTeamSkills,
  type TeamSkill,
  type TeamSkillPreview,
  type TeamSkillSourceType,
} from "../api/teamSkills";
import { destinationHref } from "../shell/spaces";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { Field } from "../ui/Field";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { Tabs } from "../ui/Tabs";
import { timeText } from "../workbench/text";
import "../styles/team-skills.css";

type Mode = "closed" | "import" | "manual";

export function SkillsLibraryView({ session }: { session: string }) {
  const { t, i18n } = useTranslation();
  const query = useTeamSkills(session);
  const { preview, save, remove } = useTeamSkillActions(session);

  const [mode, setMode] = useState<Mode>("closed");
  const [importKind, setImportKind] = useState<"folder" | "url">("folder");
  const [sourceRef, setSourceRef] = useState("");
  const [pendingPreview, setPendingPreview] = useState<TeamSkillPreview | null>(null);
  const [editingId, setEditingId] = useState<string | undefined>(undefined);
  const [editingRev, setEditingRev] = useState<number>(0);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [body, setBody] = useState("");
  const [errorText, setErrorText] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const resetForm = () => {
    setMode("closed");
    setSourceRef("");
    setPendingPreview(null);
    setEditingId(undefined);
    setEditingRev(0);
    setName("");
    setDescription("");
    setBody("");
    setErrorText(null);
  };

  const openEdit = (skill: TeamSkill) => {
    setNotice(null);
    setErrorText(null);
    setMode("manual");
    setEditingId(skill.id);
    setEditingRev(skill.revision);
    setName(skill.name);
    setDescription(skill.description);
    setBody(skill.body);
    setPendingPreview(null);
  };

  const runPreview = () => {
    if (!sourceRef.trim()) {
      setErrorText(t("teamSkills.errors.sourceRequired"));
      return;
    }
    setErrorText(null);
    setNotice(null);
    preview.mutate(
      { source_type: importKind, source_ref: sourceRef.trim() },
      {
        onSuccess: ({ preview: result }) => setPendingPreview(result),
        onError: () => setErrorText(t("teamSkills.errors.previewFailed")),
      },
    );
  };

  const confirmImportSave = () => {
    if (!pendingPreview) return;
    setErrorText(null);
    save.mutate(
      {
        name: pendingPreview.name,
        slug: pendingPreview.slug,
        description: pendingPreview.description,
        body: pendingPreview.body,
        source_type: pendingPreview.source_type,
        source_ref: pendingPreview.source_ref,
      },
      {
        onSuccess: ({ skill }) => {
          resetForm();
          setNotice(t("teamSkills.savedNotice", { name: skill.name }));
        },
        onError: () => setErrorText(t("teamSkills.errors.saveFailed")),
      },
    );
  };

  const saveManual = () => {
    if (!name.trim() || !body.trim()) {
      setErrorText(t("teamSkills.errors.fieldsRequired"));
      return;
    }
    setErrorText(null);
    const sourceType: TeamSkillSourceType = "manual";
    save.mutate(
      {
        id: editingId,
        revision: editingRev,
        name: name.trim(),
        description: description.trim(),
        body: body.trim(),
        source_type: sourceType,
        source_ref: "manual",
      },
      {
        onSuccess: ({ skill }) => {
          resetForm();
          setNotice(t("teamSkills.savedNotice", { name: skill.name }));
        },
        onError: () => setErrorText(t("teamSkills.errors.saveFailed")),
      },
    );
  };

  if (query.isPending) {
    return (
      <div className="page-body">
        <LoadingRegion label={t("teamSkills.loading")}>
          <PlaceholderBar width="50%" />
          <PlaceholderBar width="80%" />
        </LoadingRegion>
      </div>
    );
  }

  if (query.isError) {
    return (
      <div className="page-body">
        <LoadError message={t("teamSkills.errors.loadFailed")} onRetry={() => query.refetch()} />
      </div>
    );
  }

  const skills = query.data?.skills ?? [];

  return (
    <div className="page-body skills-shell">
      <div className="skills-toolbar">
        <p className="skills-meta">{t("teamSkills.subtitle")}</p>
        <div className="skills-actions">
          <Button
            size="compact"
            variant="primary"
            onClick={() => {
              setNotice(null);
              setErrorText(null);
              setPendingPreview(null);
              setMode("import");
            }}
          >
            {t("teamSkills.actions.import")}
          </Button>
          <Button
            size="compact"
            variant="ghost"
            onClick={() => {
              setNotice(null);
              setErrorText(null);
              setEditingId(undefined);
              setEditingRev(0);
              setName("");
              setDescription("");
              setBody("");
              setMode("manual");
            }}
          >
            {t("teamSkills.actions.newManual")}
          </Button>
        </div>
      </div>

      {notice ? (
        <p className="skills-meta" role="status">
          {notice}
        </p>
      ) : null}
      {errorText ? (
        <p className="skills-meta" role="alert">
          {errorText}
        </p>
      ) : null}

      {mode === "import" ? (
        <section className="skills-form" aria-label={t("teamSkills.import.heading")}>
          <h3>{t("teamSkills.import.heading")}</h3>
          <Tabs
            label={t("teamSkills.import.sourceKindLabel")}
            items={[
              { id: "folder", label: t("teamSkills.sources.folder") },
              { id: "url", label: t("teamSkills.sources.url") },
            ]}
            value={importKind}
            onChange={(value) => {
              setImportKind(value as "folder" | "url");
              setPendingPreview(null);
              setErrorText(null);
            }}
          />
          <Field
            label={importKind === "folder" ? t("teamSkills.import.folderLabel") : t("teamSkills.import.urlLabel")}
            hint={importKind === "folder" ? t("teamSkills.import.folderHint") : t("teamSkills.import.urlHint")}
          >
            {(props) => (
              <input
                {...props}
                type="text"
                value={sourceRef}
                placeholder={
                  importKind === "folder"
                    ? t("teamSkills.import.folderPlaceholder")
                    : t("teamSkills.import.urlPlaceholder")
                }
                onChange={(event) => {
                  setSourceRef(event.target.value);
                  setPendingPreview(null);
                }}
              />
            )}
          </Field>
          <div className="skills-actions">
            <Button size="compact" variant="primary" disabled={preview.isPending} onClick={runPreview}>
              {t("teamSkills.actions.preview")}
            </Button>
            <Button size="compact" variant="ghost" onClick={resetForm}>
              {t("common.cancel")}
            </Button>
          </div>

          {pendingPreview ? (
            <div className="skills-preview-box" aria-label={t("teamSkills.preview.heading")}>
              <div className="skills-card-top">
                <strong>{pendingPreview.name}</strong>
                <div className="skills-badges">
                  <Badge tone="neutral">{t(`teamSkills.sources.${pendingPreview.source_type}`)}</Badge>
                  <Badge tone="accent">{pendingPreview.slug}</Badge>
                </div>
              </div>
              <div className="skills-meta">
                <span>{t("teamSkills.preview.source", { source: pendingPreview.source_ref })}</span>
                <span>{t("teamSkills.preview.digest", { sha: pendingPreview.sha256.slice(0, 12) })}</span>
              </div>
              {pendingPreview.description ? <p className="skills-desc">{pendingPreview.description}</p> : null}
              {pendingPreview.warnings.length > 0 ? (
                <div className="skills-badges">
                  {pendingPreview.warnings.map((code) => (
                    <Badge key={code} tone="review">
                      {t(`teamSkills.warnings.${code}`, { defaultValue: code })}
                    </Badge>
                  ))}
                </div>
              ) : null}
              <pre className="skills-preview-body">{pendingPreview.body}</pre>
              <div className="skills-actions">
                <Button size="compact" variant="primary" disabled={save.isPending} onClick={confirmImportSave}>
                  {t("teamSkills.actions.confirmSave")}
                </Button>
                <Button size="compact" variant="ghost" onClick={() => setPendingPreview(null)}>
                  {t("teamSkills.actions.discardPreview")}
                </Button>
              </div>
            </div>
          ) : null}
        </section>
      ) : null}

      {mode === "manual" ? (
        <section className="skills-form" aria-label={t("teamSkills.manual.heading")}>
          <h3>{editingId ? t("teamSkills.manual.editHeading") : t("teamSkills.manual.heading")}</h3>
          <Field label={t("teamSkills.manual.nameLabel")}>
            {(props) => (
              <input
                {...props}
                type="text"
                maxLength={80}
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            )}
          </Field>
          <Field label={t("teamSkills.manual.descriptionLabel")}>
            {(props) => (
              <input
                {...props}
                type="text"
                maxLength={400}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
            )}
          </Field>
          <Field label={t("teamSkills.manual.bodyLabel")}>
            {(props) => (
              <textarea
                {...props}
                rows={5}
                maxLength={32000}
                value={body}
                onChange={(event) => setBody(event.target.value)}
              />
            )}
          </Field>
          <div className="skills-actions">
            <Button size="compact" variant="primary" disabled={save.isPending} onClick={saveManual}>
              {t("teamSkills.actions.saveSkill")}
            </Button>
            <Button size="compact" variant="ghost" onClick={resetForm}>
              {t("common.cancel")}
            </Button>
          </div>
        </section>
      ) : null}

      {skills.length === 0 ? (
        <EmptyState title={t("teamSkills.empty.title")} reason={t("teamSkills.empty.reason")} />
      ) : (
        <ul className="skills-list">
          {skills.map((skill) => (
            <li key={skill.id} className="skills-card">
              <div className="skills-card-top">
                <div className="skills-badges">
                  <strong>{skill.name}</strong>
                  <Badge tone="neutral">{skill.slug}</Badge>
                  <Badge tone="accent">{t(`teamSkills.sources.${skill.source_type}`)}</Badge>
                </div>
                <div className="skills-actions">
                  <Button size="compact" variant="ghost" onClick={() => openEdit(skill)}>
                    {t("teamAgents.edit")}
                  </Button>
                  <Button
                    size="compact"
                    variant="ghost"
                    disabled={remove.isPending}
                    onClick={() =>
                      remove.mutate(
                        { id: skill.id, revision: skill.revision },
                        { onError: () => setErrorText(t("teamSkills.errors.deleteFailed")) },
                      )
                    }
                  >
                    {t("teamSkills.actions.delete")}
                  </Button>
                </div>
              </div>
              {skill.description ? <p className="skills-desc">{skill.description}</p> : null}
              <div className="skills-meta">
                <span>{t("teamSkills.preview.source", { source: skill.source_ref })}</span>
                <span>{t("teamSkills.updatedAt", { time: timeText(i18n.language, skill.updated_at, true) })}</span>
              </div>
              <div className="skills-used-by">
                <span>{t("teamSkills.usedByLabel")}</span>
                {skill.used_by_agents.length > 0 ? (
                  skill.used_by_agents.map((agent) => (
                    <a key={agent.id} className="skills-link" href={destinationHref("team", `agent/${agent.id}`)}>
                      {agent.name}
                    </a>
                  ))
                ) : (
                  <span>{t("teamSkills.unused")}</span>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
