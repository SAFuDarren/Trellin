// SPDX-License-Identifier: Apache-2.0
import { useCallback, useState, type ReactNode } from "react";
import { FloatingLayer } from "./FloatingLayer";
import type { Dismiss, Edge, FloatingTrigger } from "./floating";
import "../styles/floating-controls.css";

/**
 * Accessible trigger button wired to a portaled `menu` or `dialog` popup.
 * Keyboard: Enter/Space toggles; ArrowDown/ArrowUp opens focused on the first or last item.
 */
export function Popover({
  label,
  trigger,
  triggerClassName,
  triggerTitle,
  className,
  placement,
  keepVisible,
  triggerId,
  triggerRef,
  disabled,
  dataCurrent,
  onOpenChange,
  panelId,
  popup,
  selectedLabel,
  children,
}: FloatingTrigger & {
  panelId: string;
  popup: "menu" | "dialog";
  selectedLabel?: string;
  children: (dismiss: Dismiss, edge: Edge) => ReactNode;
}) {
  const [element, setElement] = useState<HTMLButtonElement | null>(null);
  const [edge, setEdge] = useState<Edge>("first");
  const open = element !== null;
  const close = useCallback(() => {
    setElement(null);
    onOpenChange?.(false);
  }, [onOpenChange]);

  function show(button: HTMLButtonElement, initialEdge: Edge = "first") {
    setEdge(initialEdge);
    setElement(button);
    onOpenChange?.(true);
  }

  return (
    <>
      <button
        ref={triggerRef}
        id={triggerId}
        type="button"
        className={triggerClassName ? `floating-trigger ${triggerClassName}` : "floating-trigger"}
        aria-label={label}
        aria-description={selectedLabel}
        title={selectedLabel ?? triggerTitle ?? label}
        aria-haspopup={popup}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        data-current={dataCurrent || undefined}
        disabled={disabled}
        onClick={(event) => {
          if (!open) show(event.currentTarget);
          else {
            event.currentTarget.focus({ preventScroll: true });
            close();
          }
        }}
        onKeyDown={(event) => {
          if (open || (event.key !== "ArrowDown" && event.key !== "ArrowUp")) return;
          event.preventDefault();
          show(event.currentTarget, event.key === "ArrowUp" ? "last" : "first");
        }}
      >
        {trigger ?? label}
      </button>
      {element && (
        <FloatingLayer
          element={element}
          className={className}
          placement={placement}
          keepVisible={keepVisible}
          dialog={popup === "dialog" ? { id: panelId, label } : undefined}
          onDismiss={close}
        >
          {(dismiss) => children(dismiss, edge)}
        </FloatingLayer>
      )}
    </>
  );
}
