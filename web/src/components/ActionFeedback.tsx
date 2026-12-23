// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";
import { Toast, type ToastTone } from "../ui/Toast";

export type FeedbackTone = ToastTone;

type Props = {
  message: string;
  tone?: FeedbackTone;
  action?: { label: string; disabled: boolean; run: () => void };
  onDismiss: () => void;
};

export function ActionFeedback({ message, tone = "info", action, onDismiss }: Props) {
  const { t } = useTranslation();
  return (
    <Toast
      message={message}
      tone={tone}
      action={action ? { label: action.label, disabled: action.disabled, onAction: action.run } : undefined}
      dismissLabel={t("graphActions.dismiss")}
      onDismiss={onDismiss}
    />
  );
}
