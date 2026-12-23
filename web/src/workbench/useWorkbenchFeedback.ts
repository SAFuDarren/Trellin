// SPDX-License-Identifier: Apache-2.0
import { useEffect, useRef, useState } from "react";
import {
  sameResearchLink,
  type ProjectCanvasOperation,
  type ResearchLink,
  type useProjectCanvas,
} from "../api/projectCanvas";

type CanvasController = ReturnType<typeof useProjectCanvas>;

/**
 * Manages transient workbench toast notices (copy, canvas link undo, layout reset undo)
 * and their auto-dismiss timers (#226).
 */
export function useWorkbenchFeedback(session: string, canvas: CanvasController) {
  const [copyNotice, setCopyNotice] = useState<{ id: number; copied: boolean }>();
  const [linkFeedback, setLinkFeedback] = useState<{ session: string; removed: ResearchLink | null }>();
  const [layoutFeedback, setLayoutFeedback] = useState<{
    session: string;
    positions: Record<string, { x: number; y: number }> | null;
  }>();
  const copySequence = useRef(0);

  useEffect(() => {
    if (!copyNotice) return;
    const timer = window.setTimeout(() => setCopyNotice(undefined), 4200);
    return () => window.clearTimeout(timer);
  }, [copyNotice]);
  useEffect(() => {
    if (!linkFeedback || canvas.saving) return;
    const timer = window.setTimeout(() => setLinkFeedback(undefined), linkFeedback.removed ? 6500 : 4200);
    return () => window.clearTimeout(timer);
  }, [linkFeedback, canvas.saving]);
  useEffect(() => {
    if (!layoutFeedback || canvas.saving) return;
    const timer = window.setTimeout(() => setLayoutFeedback(undefined), layoutFeedback.positions ? 6500 : 4200);
    return () => window.clearTimeout(timer);
  }, [layoutFeedback, canvas.saving]);

  const removedLink = linkFeedback?.session === session ? linkFeedback.removed : null;
  const resetPositions = layoutFeedback?.session === session ? layoutFeedback.positions : null;
  const canRestorePositions = Boolean(
    resetPositions && !canvas.saving && !canvas.loading && !canvas.loadError && Object.keys(resetPositions).length > 0,
  );
  const canRestoreLink = Boolean(
    removedLink &&
      !canvas.saving &&
      !canvas.loading &&
      !canvas.loadError &&
      [removedLink.source, removedLink.target].every((id) => canvas.claims?.some((claim) => claim.id === id)) &&
      !canvas.layout.links.some((link) => sameResearchLink(link, removedLink)),
  );

  const applyCanvas = (operation: ProjectCanvasOperation) => {
    if (operation.action === "move") return canvas.apply(operation);
    if (operation.action === "reset-layout") {
      const previous = { ...canvas.layout.positions };
      return canvas.apply(operation, (layout) => {
        if (Object.keys(previous).length > 0 && Object.keys(layout.positions).length === 0) {
          setLayoutFeedback({ session, positions: previous });
        }
      });
    }
    canvas.apply(operation, (layout) => {
      const exists = layout.links.some((link) => sameResearchLink(link, operation));
      if (operation.action === "unlink" && !exists) setLinkFeedback({ session, removed: operation });
      if (operation.action === "link" && exists) {
        setLinkFeedback((current) =>
          current?.session === session && sameResearchLink(current.removed, operation) ? undefined : current,
        );
      }
    });
  };

  const restoreLayout = () => {
    if (!resetPositions || !canRestorePositions) return;
    canvas.restorePositions(resetPositions, () => {
      setLayoutFeedback({ session, positions: null });
    });
  };

  const restoreLink = () => {
    if (!removedLink || !canRestoreLink) return;
    canvas.apply({ ...removedLink, action: "link" }, (layout) => {
      if (layout.links.some((link) => sameResearchLink(link, removedLink))) {
        setLinkFeedback({ session, removed: null });
      }
    });
  };

  const copy = async (text: string) => {
    const id = ++copySequence.current;
    let copied = false;
    try {
      await navigator.clipboard.writeText(text);
      copied = true;
    } catch {
      // Keep the menu action local and report browsers' clipboard denials.
    }
    if (id === copySequence.current) setCopyNotice({ id, copied });
  };

  return {
    copyNotice,
    setCopyNotice,
    linkFeedback,
    setLinkFeedback,
    layoutFeedback,
    setLayoutFeedback,
    removedLink,
    resetPositions,
    canRestorePositions,
    canRestoreLink,
    applyCanvas,
    restoreLayout,
    restoreLink,
    copy,
  };
}
