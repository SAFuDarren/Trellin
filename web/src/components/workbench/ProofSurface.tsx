// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";
import { Button } from "../../ui/Button";
import { LoadError, LoadingRegion, PlaceholderBar } from "../../ui/LoadingState";
import { errorText } from "../../workbench/errorText";
import type { CardSize, Graph, NodeWork, View } from "../../workbench/graph";
import { nodeTitle } from "../../workbench/text";
import type { GraphNode, ImpactPreview } from "../../workbench/types";
import type { CardSizes } from "../../workbench/useLayout";
import type { FloatingGroup } from "../FloatingControls";
import { GraphView } from "../GraphView";
import { WorkbenchIcon } from "../Icons";

const NO_CARD_SIZES = {};

/**
 * Open proof graph surface with lens switcher, impact premise bar, and loading/error states (#226).
 */
export function ProofSurface({
  graph,
  claimId,
  goal,
  view,
  onChangeView,
  showReview,
  onToggleDetails,
  assumption,
  impactPreview,
  impactFetching,
  impactError,
  selected,
  workByNode,
  running,
  queued,
  cardSizes,
  onResizeCard,
  onSelectNode,
  nodeActions,
  snapshotError,
  snapshotFetching,
  onRetrySnapshot,
}: {
  graph: Graph | null;
  claimId: string | null;
  goal: GraphNode | undefined;
  view: View;
  onChangeView: (view: View) => void;
  showReview: boolean;
  onToggleDetails: () => void;
  assumption: GraphNode | undefined;
  impactPreview: ImpactPreview | undefined;
  impactFetching: boolean;
  impactError: unknown;
  selected: string | null;
  workByNode: Map<string, NodeWork>;
  running: number;
  queued: number;
  cardSizes: CardSizes | undefined;
  onResizeCard: (id: string, size: CardSize) => void;
  onSelectNode: (id: string) => void;
  nodeActions: (id: string) => FloatingGroup[];
  snapshotError: unknown;
  snapshotFetching: boolean;
  onRetrySnapshot: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="proof-surface">
      {graph && claimId ? (
        <>
          <div className="proof-tools">
            <div
              className="segmented proof-lenses"
              role="group"
              aria-label={t("views.label")}
              aria-describedby={view === "references" ? "proof-references-description" : undefined}
            >
              {(["proof", "references", "impact"] as const).map((lens) => (
                <Button unstyled key={lens} aria-pressed={view === lens} onClick={() => onChangeView(lens)}>
                  {t(`views.${lens}`)}
                </Button>
              ))}
            </div>
            <Button
              unstyled
              id="proof-details-toggle"
              className="button"
              aria-label={t("canvasShell.details")}
              title={t("canvasShell.details")}
              aria-expanded={showReview}
              aria-controls="review"
              onClick={onToggleDetails}
            >
              <WorkbenchIcon name="details" />
              <span>{t("canvasShell.details")}</span>
            </Button>
          </div>
          {view === "references" && (
            <p id="proof-references-description" className="proof-view-description">
              {t("views.referencesDescription")}
            </p>
          )}
          {view === "impact" && (
            <div className="impact-bar" data-error={impactError && !impactFetching ? "true" : undefined}>
              {graph.hypotheses.length > 0 && (
                <>
                  <label htmlFor="premise-select">{t("impact.preview")}</label>
                  {/* trellin-native: Compact premise picker in the impact toolbar with native htmlFor association and keyboard type-ahead. */}
                  <select
                    id="premise-select"
                    value={assumption?.id ?? ""}
                    onChange={(event) => onSelectNode(event.target.value)}
                  >
                    {graph.hypotheses.map((premise) => (
                      <option key={premise.id} value={premise.id}>
                        {nodeTitle(t, premise)}
                      </option>
                    ))}
                  </select>
                </>
              )}
              <span role="status">
                {impactFetching
                  ? t("impact.loading")
                  : impactError
                    ? errorText(t, impactError, "requestErrors.impact")
                    : graph.hypotheses.length
                      ? t("impact.readOnly")
                      : t("impact.noPremise")}
              </span>
            </div>
          )}
          {graph.order.length === 1 && goal && view === "proof" && (
            <p className="main-proof-empty">{t("projectCanvas.proofEmpty")}</p>
          )}
          {graph.order.length > 0 && (
            <section className="graph-area main-proof-graph" aria-label={t("graph.label")}>
              <GraphView
                key={claimId}
                graph={graph}
                view={view}
                selected={selected}
                assumption={assumption?.id ?? null}
                impact={impactPreview}
                work={workByNode}
                running={running}
                queued={queued}
                cardSizes={cardSizes ?? NO_CARD_SIZES}
                onResizeCard={onResizeCard}
                onSelect={onSelectNode}
                nodeActions={nodeActions}
              />
            </section>
          )}
        </>
      ) : snapshotError ? (
        <LoadError
          fill
          message={errorText(t, snapshotError, "graphActions.claimUnavailable")}
          onRetry={onRetrySnapshot}
          retrying={snapshotFetching}
          announce={!showReview}
        />
      ) : (
        <LoadingRegion className="proof-surface-placeholder" label={t("notice.loadingClaim")} announce={!showReview}>
          <div className="proof-surface-placeholder-bar" aria-hidden="true">
            <PlaceholderBar variant="button" width="210px" />
            <PlaceholderBar variant="button" width="88px" />
          </div>
          <div className="proof-surface-placeholder-canvas" aria-hidden="true">
            <div className="proof-surface-placeholder-card">
              <PlaceholderBar variant="title" width="70%" />
              <PlaceholderBar width="92%" />
              <PlaceholderBar width="54%" />
            </div>
            <div className="proof-surface-placeholder-row">
              <div className="proof-surface-placeholder-card">
                <PlaceholderBar variant="title" width="65%" />
                <PlaceholderBar width="88%" />
              </div>
              <div className="proof-surface-placeholder-card">
                <PlaceholderBar variant="title" width="75%" />
                <PlaceholderBar width="80%" />
              </div>
            </div>
          </div>
        </LoadingRegion>
      )}
    </div>
  );
}
