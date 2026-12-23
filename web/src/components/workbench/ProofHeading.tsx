// SPDX-License-Identifier: Apache-2.0
import type { RefObject } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "../../ui/Button";
import type { Graph } from "../../workbench/graph";
import { nodeTitle } from "../../workbench/text";
import type { GraphNode } from "../../workbench/types";
import { Chevron } from "../Icons";

/**
 * Breadcrumb heading shown when a proof surface is open in the workbench (#226).
 */
export function ProofHeading({
  proofReturnRef,
  graph,
  goal,
  proofPathNode,
  onCloseProof,
  onSelectNode,
}: {
  proofReturnRef: RefObject<HTMLButtonElement | null>;
  graph: Graph | null;
  goal: GraphNode | undefined;
  proofPathNode: GraphNode | null;
  onCloseProof: () => void;
  onSelectNode: (id: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <nav className="resource-path proof-path" aria-label={t("navigation.resourcePath")}>
      <Button
        unstyled
        ref={proofReturnRef}
        aria-label={t("canvasShell.map")}
        title={t("canvasShell.map")}
        className="conversation-text-action proof-return"
        onClick={onCloseProof}
      >
        <span aria-hidden="true">‹</span> <span className="proof-return-label">{t("canvasShell.map")}</span>
      </Button>
      <h1 title={graph?.claim.title ?? undefined} aria-current={proofPathNode ? undefined : "page"}>
        {proofPathNode && goal ? (
          <Button unstyled className="resource-path-hop" onClick={() => onSelectNode(goal.id)}>
            {graph?.claim.title || t("graph.label")}
          </Button>
        ) : (
          graph?.claim.title || t("graph.label")
        )}
      </h1>
      {proofPathNode && (
        <>
          <Chevron />
          <span
            className="resource-path-current"
            aria-current="page"
            title={nodeTitle(t, proofPathNode, { full: true })}
          >
            {nodeTitle(t, proofPathNode)}
          </span>
        </>
      )}
    </nav>
  );
}
