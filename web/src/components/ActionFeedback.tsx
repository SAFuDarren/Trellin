// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";

export type FeedbackTone = "info" | "success" | "error";

type Props = {
  message: string;
  tone?: FeedbackTone;
  action?: { label: string; disabled: boolean; run: () => void };
  onDismiss: () => void;
};

export function ActionFeedback({ message, tone = "info", action, onDismiss }: Props) {
  const { t } = useTranslation();
  return (
    <div className="workbench-action-toast" data-tone={tone} role="status">
      <span>{message}</span>
      {action && (
        <button type="button" className="conversation-text-action" disabled={action.disabled} onClick={action.run}>
          {action.label}
        </button>
      )}
      <button type="button" className="conversation-text-action" onClick={onDismiss}>
        {t("graphActions.dismiss")}
      </button>
    </div>
  );
}
