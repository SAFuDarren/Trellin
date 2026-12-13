// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";
import type { CanvasIdea, IdeaLayer, ProjectClaim } from "../../api/projectCanvas";
import { Picker } from "../FloatingControls";

/** Keep hidden and off-screen ideas reachable without changing the map's visibility or zoom. */
export function IdeaBrowser({
  ideas,
  claims,
  layer,
  onOpen,
}: {
  ideas: readonly CanvasIdea[];
  claims: readonly ProjectClaim[];
  layer: IdeaLayer;
  onOpen: (idea: CanvasIdea) => void;
}) {
  const { t } = useTranslation();
  const claimTitles = new Map(claims.map((claim) => [claim.id, claim.title]));
  const options = ideas.map((idea) => {
    const context = idea.anchor_claim_id && claimTitles.get(idea.anchor_claim_id);
    const hidden = !layer.visible || layer.hidden.has(idea.id);
    return {
      id: idea.id,
      label: idea.title,
      detail: [
        hidden && t("projectCanvas.ideas.hidden"),
        context,
        t(idea.linked_offer_ids?.length ? "projectCanvas.ideas.offered" : "projectCanvas.ideas.unstarted"),
      ]
        .filter(Boolean)
        .join(" · "),
      onSelect: () => onOpen(idea),
    };
  });
  if (!ideas.length) return null;
  return (
    <section className="workbench-map-status" aria-label={t("projectCanvas.ideas.layer")}>
      {layer.available && (
        <label className="idea-related-option">
          <input
            type="checkbox"
            checked={layer.visible}
            disabled={layer.busy}
            onChange={(event) => layer.change(event.target.checked)}
          />
          {t("projectCanvas.ideas.layer")}
        </label>
      )}
      <Picker
        label={t("projectCanvas.ideas.find")}
        triggerClassName="button"
        searchLabel={t("projectCanvas.ideas.search")}
        emptyLabel={t("projectCanvas.ideas.noMatches")}
        className="project-canvas-popover"
        groups={[{ options }]}
      />
      {layer.failed && <span role="alert">{t("projectCanvas.ideas.visibilityFailed")}</span>}
    </section>
  );
}
