import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../../api/client";
import { workspaceId } from "../../api/workspaceEvents";
import {
  IDEA_RELATIONS,
  type CanvasIdea,
  type CanvasIdeaOperation,
  type IdeaLayer,
  type IdeaRelation,
  type ProjectClaim,
} from "../../api/projectCanvas";
import { newResearchIssueHref, openIdeaIssue, researchIssueHref, workbenchHref } from "../../shell/route";
import { Button } from "../../ui/Button";

export function IdeaPane({
  workspace,
  claims,
  initialAnchor,
  initialNode,
  layer,
  onOpen,
  editing,
  onApply,
  onDone,
}: {
  workspace?: string;
  claims: readonly ProjectClaim[];
  initialAnchor?: string | null;
  initialNode?: string;
  layer: IdeaLayer;
  onOpen: (claim: string, node: string | null) => void;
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
  const [errorKind, setErrorKind] = useState<"conflict" | "failed" | null>(null);

  const otherClaims = claims.filter((claim) => claim.id !== anchor);
  const linkedOffers = editing?.linked_offer_ids ?? [];
  const source = editing?.anchor_claim_id ?? initialAnchor;
  const sourceNode = editing?.proof_node_id ?? initialNode;
  const savedLinks = claims.filter(({ id }) => editing?.related_claim_ids.includes(id));

  function toggleRelated(id: string) {
    setRelated((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]));
  }

  function recordError(err: unknown) {
    const isConflict =
      err instanceof ApiError && (err.code === "project_canvas.conflict" || err.message === "project_canvas.conflict");
    setErrorKind(isConflict ? "conflict" : "failed");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed || saving) return;
    setSaving(true);
    setErrorKind(null);
    const cleanedRelated = related.filter((id) => id !== anchor);
    try {
      if (editing) {
        await onApply({
          action: "update",
          id: editing.id,
          ...(editing.revision ? { revision: editing.revision } : {}),
          title: trimmed,
          note,
          relation,
          anchor_claim_id: anchor || null,
          related_claim_ids: cleanedRelated,
          ...(anchor !== source && sourceNode ? { proof_node_id: null } : {}),
        });
      } else {
        await onApply({
          action: "create",
          title: trimmed,
          note,
          relation,
          anchor_claim_id: anchor || null,
          related_claim_ids: cleanedRelated,
          ...(sourceNode && anchor === source ? { proof_node_id: sourceNode } : {}),
        });
      }
      onDone();
    } catch (err) {
      recordError(err);
    } finally {
      setSaving(false);
    }
  }

  async function toggleArchive() {
    if (!editing || saving) return;
    setSaving(true);
    setErrorKind(null);
    try {
      await onApply({
        action: editing.archived ? "unarchive" : "archive",
        id: editing.id,
        ...(editing.revision ? { revision: editing.revision } : {}),
      });
      onDone();
    } catch (err) {
      recordError(err);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!editing || saving) return;
    setSaving(true);
    setErrorKind(null);
    try {
      await onApply({ action: "delete", id: editing.id });
      onDone();
    } catch (err) {
      recordError(err);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="project-entry-form idea-editor" onSubmit={(event) => void submit(event)}>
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

      {editing && layer.available && (
        <label className="project-entry-check">
          <input
            type="checkbox"
            checked={!layer.hidden.has(editing.id)}
            disabled={layer.busy || saving}
            onChange={(event) => layer.change(event.target.checked, editing.id)}
          />
          {t("projectCanvas.ideas.showOne")}
        </label>
      )}
      {editing && layer.failed && <p role="alert">{t("projectCanvas.ideas.visibilityFailed")}</p>}
      {!layer.visible && layer.available && (
        <p className="project-entry-note">{t("projectCanvas.ideas.layerHidden")}</p>
      )}
      {source && sourceNode && !editing && anchor === source && (
        <p className="project-entry-note">{t("projectCanvas.ideas.capturingNode")}</p>
      )}
      {editing && source && (
        <a
          href={workbenchHref({ claimId: source, nodeId: sourceNode ?? undefined })}
          onClick={(event) => {
            event.preventDefault();
            onOpen(source, sourceNode ?? null);
          }}
        >
          {t(sourceNode ? "projectCanvas.ideas.openNode" : "projectCanvas.ideas.openClaim")}
        </a>
      )}
      <label>
        {t("projectCanvas.ideas.relationLabel")}
        {/* trellin-native: Fixed relation enum inside the idea form with native keyboard selection. */}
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
          {/* trellin-native: Anchor result selector inside the idea form; preserve label association and Escape isolation. */}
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
          <small>{t("projectCanvas.ideas.relatedHint")}</small>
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

      {savedLinks.length > 0 && (
        <div className="stack">
          <span className="field-label">{t("projectCanvas.ideas.linkedClaims")}</span>
          {savedLinks.map((result) => (
            <a
              key={result.id}
              href={workbenchHref({ claimId: result.id })}
              onClick={(event) => {
                event.preventDefault();
                onOpen(result.id, null);
              }}
            >
              {result.title}
            </a>
          ))}
        </div>
      )}
      {linkedOffers.length > 0 && (
        <div className="stack">
          <span className="field-label">{t("projectCanvas.ideas.linkedIssues")}</span>
          <ul>
            {linkedOffers.map((offerId) => (
              <li key={offerId}>
                <a href={researchIssueHref(offerId)} onClick={onDone}>
                  {offerId.slice(-8).toUpperCase()}
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}

      {errorKind && (
        <p className="project-entry-status" role="alert">
          {t(errorKind === "conflict" ? "projectCanvas.ideas.conflict" : "projectCanvas.ideas.saveFailed")}
        </p>
      )}

      <div className="project-entry-buttons">
        <Button unstyled type="submit" className="button primary" disabled={saving || !title.trim()}>
          {t(editing ? "projectCanvas.ideas.save" : "projectCanvas.ideas.create")}
        </Button>
        {editing && (
          <>
            <a
              className="button"
              href={newResearchIssueHref(anchor || undefined)}
              aria-disabled={!workspaceId(workspace)}
              title={workspaceId(workspace) ? undefined : t("squadRun.errors.identity")}
              onClick={(event) => {
                event.preventDefault();
                if (!workspaceId(workspace)) return;
                openIdeaIssue(event.currentTarget.hash, workspace, editing.id);
                onDone();
              }}
            >
              {t("projectCanvas.ideas.turnIntoIssue")}
            </a>
            <Button unstyled type="button" className="button" disabled={saving} onClick={() => void toggleArchive()}>
              {t(editing.archived ? "projectCanvas.ideas.restore" : "projectCanvas.ideas.archive")}
            </Button>
            <Button unstyled type="button" className="button" disabled={saving} onClick={() => void remove()}>
              {t("projectCanvas.ideas.delete")}
            </Button>
          </>
        )}
      </div>
    </form>
  );
}
