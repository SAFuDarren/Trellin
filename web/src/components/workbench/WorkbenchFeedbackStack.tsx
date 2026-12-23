// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";
import type { ResearchLink } from "../../api/projectCanvas";
import { ActionFeedback } from "../ActionFeedback";
import { errorText } from "../../workbench/errorText";

/**
 * Stacked transient feedback banners for workbench actions (#226).
 */
export function WorkbenchFeedbackStack({
  session,
  claimId,
  recordedGoal,
  onDismissRecordedGoal,
  onInspectClaim,
  saveError,
  saving,
  canRetrySave,
  onRetrySave,
  onDismissSaveError,
  addressNotice,
  onDismissAddressNotice,
  copyNotice,
  onDismissCopyNotice,
  linkFeedback,
  removedLink,
  canRestoreLink,
  onRestoreLink,
  onDismissLinkFeedback,
  layoutFeedback,
  resetPositions,
  canRestorePositions,
  onRestoreLayout,
  onDismissLayoutFeedback,
}: {
  session: string;
  claimId: string | null;
  recordedGoal: string | null;
  onDismissRecordedGoal: () => void;
  onInspectClaim: (id: string) => void;
  saveError: unknown;
  saving: boolean;
  canRetrySave: boolean;
  onRetrySave: () => void;
  onDismissSaveError: () => void;
  addressNotice: "missingClaim" | "missingNode" | null;
  onDismissAddressNotice: () => void;
  copyNotice?: { id: number; copied: boolean };
  onDismissCopyNotice: () => void;
  linkFeedback?: { session: string; removed: ResearchLink | null };
  removedLink: ResearchLink | null;
  canRestoreLink: boolean;
  onRestoreLink: () => void;
  onDismissLinkFeedback: () => void;
  layoutFeedback?: { session: string; positions: Record<string, { x: number; y: number }> | null };
  resetPositions: Record<string, { x: number; y: number }> | null;
  canRestorePositions: boolean;
  onRestoreLayout: () => void;
  onDismissLayoutFeedback: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="workbench-action-feedback" aria-live="polite">
      <div className="workbench-action-feedback-stack">
        {recordedGoal && (
          <ActionFeedback
            tone="success"
            message={t("canvasShell.goalAdded")}
            action={
              claimId !== recordedGoal
                ? {
                    label: t("canvasShell.viewOnMap"),
                    disabled: false,
                    run: () => {
                      onInspectClaim(recordedGoal);
                      onDismissRecordedGoal();
                    },
                  }
                : undefined
            }
            onDismiss={onDismissRecordedGoal}
          />
        )}
        {Boolean(saveError) && (
          <ActionFeedback
            tone="error"
            message={errorText(t, saveError, "errors.project_canvas.unavailable")}
            action={canRetrySave ? { label: t("common.retry"), disabled: saving, run: onRetrySave } : undefined}
            onDismiss={onDismissSaveError}
          />
        )}
        {addressNotice && (
          <ActionFeedback
            tone="info"
            message={t(`workbenchAddress.${addressNotice}`)}
            onDismiss={onDismissAddressNotice}
          />
        )}
        {copyNotice && (
          <ActionFeedback
            key={copyNotice.id}
            tone={copyNotice.copied ? "success" : "error"}
            message={t(copyNotice.copied ? "graphActions.copied" : "graphActions.copyFailed")}
            onDismiss={onDismissCopyNotice}
          />
        )}
        {linkFeedback?.session === session && (
          <ActionFeedback
            tone={removedLink ? "info" : "success"}
            message={t(removedLink ? "projectCanvas.linkRemoved" : "projectCanvas.linkRestored")}
            action={
              removedLink
                ? { label: t("projectCanvas.undo"), disabled: !canRestoreLink, run: onRestoreLink }
                : undefined
            }
            onDismiss={onDismissLinkFeedback}
          />
        )}
        {layoutFeedback?.session === session && (
          <ActionFeedback
            tone={resetPositions ? "info" : "success"}
            message={t(resetPositions ? "projectCanvas.layoutReset" : "projectCanvas.layoutRestored")}
            action={
              resetPositions
                ? { label: t("projectCanvas.undo"), disabled: !canRestorePositions, run: onRestoreLayout }
                : undefined
            }
            onDismiss={onDismissLayoutFeedback}
          />
        )}
      </div>
    </div>
  );
}
