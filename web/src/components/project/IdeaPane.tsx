import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import {
  IDEA_RELATIONS,
  type CanvasIdea,
  type CanvasIdeaOperation,
  type IdeaRelation,
  type ProjectClaim,
} from "../../api/projectCanvas";
import { newResearchIssueHref } from "../../shell/route";

export function IdeaPane({
  claims,
  initialAnchor,
  editing,
  onApply,
  onDone,
}: {
  claims: readonly ProjectClaim[];
  initialAnchor?: string | null;
  editing?: CanvasIdea | null;
  onApply: (operation: CanvasIdeaOperation) => Promise<unknown>;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const [title, setTitle] = useState(editing?.title ?? "");
  const [note, setNote] = useState(editing?.note ?? "");
  const [relation, setRelation] = useState<IdeaRelation>(editing?.relation ?? (initialAnchor ? "extension" : "note"));
  const [anchor, setAnchor] = useState<string>(editing?.anchor_claim_id ?? initialAnchor ?? "");
  const [related, setRelated] = useState<string[]>(editing?.related_claim_ids ?? []);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(false);

  const otherClaims = claims.filter((claim) => claim.id !== anchor);

  function toggleRelated(id: string) {
    setRelated((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]));
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed || saving) return;
    setSaving(true);
    setError(false);
    const cleanedRelated = related.filter((id) => id !== anchor);
    try {
      if (editing) {
        await onApply({
          action: "update",
          id: editing.id,
          title: trimmed,
          note,
          relation,
          anchor_claim_id: anchor || null,
          related_claim_ids: cleanedRelated,
        });
      } else {
        await onApply({
          action: "create",
          title: trimmed,
          note,
          relation,
          anchor_claim_id: anchor || null,
          related_claim_ids: cleanedRelated,
        });
      }
      onDone();
    } catch {
      setError(true);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!editing || saving) return;
    setSaving(true);
    setError(false);
    try {
      await onApply({ action: "delete", id: editing.id });
      onDone();
    } catch {
      setError(true);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="project-entry-form" onSubmit={(event) => void submit(event)}>
      <label>
        {t("projectCanvas.ideas.titleLabel")}
        <input
          type="text"
          value={title}
          maxLength={160}
          required
          placeholder={t("projectCanvas.ideas.titlePlaceholder")}
          onChange={({ target }) => setTitle(target.value)}
        />
      </label>

      <label>
        {t("projectCanvas.ideas.relationLabel")}
        <select value={relation} onChange={({ target }) => setRelation(target.value as IdeaRelation)}>
          {IDEA_RELATIONS.map((kind) => (
            <option key={kind} value={kind}>
              {t(`projectCanvas.ideas.relations.${kind}`)}
            </option>
          ))}
        </select>
      </label>

      {claims.length > 0 && (
        <label>
          {t("projectCanvas.ideas.anchorLabel")}
          <select
            value={anchor}
            onChange={({ target }) => {
              setAnchor(target.value);
              setRelated((prev) => prev.filter((id) => id !== target.value));
            }}
          >
            <option value="">{t("projectCanvas.ideas.noAnchor")}</option>
            {claims.map((claim) => (
              <option key={claim.id} value={claim.id}>
                {claim.title}
              </option>
            ))}
          </select>
        </label>
      )}

      {otherClaims.length > 0 && (
        <fieldset className="idea-related-fieldset">
          <legend>{t("projectCanvas.ideas.relatedLabel")}</legend>
          <div className="idea-related-list">
            {otherClaims.map((claim) => (
              <label key={claim.id} className="idea-related-option">
                <input
                  type="checkbox"
                  checked={related.includes(claim.id)}
                  disabled={!related.includes(claim.id) && related.length >= 8}
                  onChange={() => toggleRelated(claim.id)}
                />
                <span>{claim.title}</span>
              </label>
            ))}
          </div>
        </fieldset>
      )}

      <label>
        {t("projectCanvas.ideas.noteLabel")}
        <textarea
          rows={4}
          maxLength={2000}
          value={note}
          placeholder={t("projectCanvas.ideas.notePlaceholder")}
          onChange={({ target }) => setNote(target.value)}
        />
      </label>

      {error && (
        <p className="project-entry-status" role="alert">
          {t("projectCanvas.ideas.saveFailed")}
        </p>
      )}

      <div className="project-entry-buttons">
        <button type="submit" className="button primary" disabled={saving || !title.trim()}>
          {t(editing ? "projectCanvas.ideas.save" : "projectCanvas.ideas.create")}
        </button>
        {editing && (
          <>
            <a
              className="button"
              href={newResearchIssueHref(anchor || undefined)}
              onClick={() => {
                onDone();
              }}
            >
              {t("projectCanvas.ideas.turnIntoIssue")}
            </a>
            <button type="button" className="button" disabled={saving} onClick={() => void remove()}>
              {t("projectCanvas.ideas.delete")}
            </button>
          </>
        )}
      </div>
    </form>
  );
}
