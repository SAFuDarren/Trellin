// SPDX-License-Identifier: Apache-2.0
import { Button } from "./Button";

export type ToastTone = "info" | "success" | "error";

export type ToastAction = {
  label: string;
  disabled?: boolean;
  onAction: () => void;
};

export type ToastProps = {
  message: string;
  tone?: ToastTone;
  action?: ToastAction;
  dismissLabel: string;
  onDismiss: () => void;
  className?: string;
};

/**
 * Status toast using `role="status"` with optional action and dismiss controls (#226).
 * Keyboard: action and dismiss are standard buttons reachable via Tab and activated with Enter/Space.
 */
export function Toast({ message, tone = "info", action, dismissLabel, onDismiss, className }: ToastProps) {
  const classes = className ? `workbench-action-toast ${className}` : "workbench-action-toast";
  return (
    <div className={classes} data-tone={tone} role="status">
      <span>{message}</span>
      {action && (
        <Button unstyled className="conversation-text-action" disabled={action.disabled} onClick={action.onAction}>
          {action.label}
        </Button>
      )}
      <Button unstyled className="conversation-text-action" onClick={onDismiss}>
        {dismissLabel}
      </Button>
    </div>
  );
}
