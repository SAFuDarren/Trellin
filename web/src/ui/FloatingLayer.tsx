// SPDX-License-Identifier: Apache-2.0
import { useCallback, useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { positionPanel, type Dismiss, type Placement, type Point } from "./floating";
import "../styles/floating-controls.css";

/**
 * Portaled floating layer anchored to a trigger button or pointer point.
 * Keyboard: Escape dismisses and restores focus; Tab past the first/last control exits from the trigger.
 */
export function FloatingLayer({
  element,
  point,
  className,
  placement = "bottom-start",
  keepVisible,
  dialog,
  dismissOnAnchor = false,
  onDismiss,
  children,
}: {
  element: HTMLButtonElement;
  point?: Point;
  className?: string;
  placement?: Placement;
  keepVisible?: RefObject<HTMLElement | null>;
  dialog?: { id: string; label: string };
  dismissOnAnchor?: boolean;
  onDismiss: () => void;
  children: (dismiss: Dismiss) => ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  // A native dialog owns its top layer, including controls portaled into it.
  const host = element.closest<HTMLDialogElement>("dialog[open]") ?? document.body;
  const dismiss = useCallback<Dismiss>(
    (restoreFocus = true) => {
      if (restoreFocus) element.focus({ preventScroll: true });
      onDismiss();
    },
    [element, onDismiss],
  );

  useLayoutEffect(() => {
    const floating = panel.current;
    if (!floating) return;
    const place = () => positionPanel(element, floating, placement, keepVisible?.current, point);
    place();
    const resize = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(place);
    resize?.observe(element);
    resize?.observe(floating);
    if (keepVisible?.current) resize?.observe(keepVisible.current);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    window.visualViewport?.addEventListener("resize", place);
    window.visualViewport?.addEventListener("scroll", place);
    host.addEventListener("animationend", place);
    (floating.querySelector<HTMLElement>("[data-floating-focus]") ?? floating).focus({ preventScroll: true });
    return () => {
      resize?.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
      window.visualViewport?.removeEventListener("resize", place);
      window.visualViewport?.removeEventListener("scroll", place);
      host.removeEventListener("animationend", place);
    };
  }, [element, host, keepVisible, placement, point]);

  useEffect(() => {
    const floating = panel.current;
    if (!floating) return;

    const inside = (target: EventTarget | null) =>
      target instanceof Node && (element.contains(target) || floating.contains(target));
    const pointerDown = (event: PointerEvent) => {
      const { target } = event;
      if (target instanceof Node && (floating.contains(target) || (!dismissOnAnchor && element.contains(target)))) {
        return;
      }
      const hadFocus = inside(document.activeElement);
      dismiss(false);
      if (hadFocus) {
        window.requestAnimationFrame(() => {
          if (document.activeElement === document.body && element.isConnected) element.focus({ preventScroll: true });
        });
      }
    };
    const keyDown = (event: globalThis.KeyboardEvent) => {
      if (!inside(event.target) || event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        dismiss();
      }
      if (event.key === "Tab" && floating.contains(document.activeElement)) {
        const stops = Array.from(
          floating.querySelectorAll<HTMLElement>(
            'input:not(:disabled), button:not(:disabled), a[href], [tabindex="0"]',
          ),
        ).filter((element) => element.tabIndex >= 0);
        const index = stops.indexOf(document.activeElement as HTMLElement);
        // Leave the portal from the trigger's position in the page's tab order.
        if (index < 0 || (event.shiftKey ? index === 0 : index === stops.length - 1)) dismiss();
      }
    };
    const focusIn = (event: FocusEvent) => {
      if (!inside(event.target)) dismiss(false);
    };
    const navigation = () => dismiss(false);
    document.addEventListener("pointerdown", pointerDown, true);
    document.addEventListener("keydown", keyDown, true);
    document.addEventListener("focusin", focusIn);
    window.addEventListener("hashchange", navigation);
    return () => {
      document.removeEventListener("pointerdown", pointerDown, true);
      document.removeEventListener("keydown", keyDown, true);
      document.removeEventListener("focusin", focusIn);
      window.removeEventListener("hashchange", navigation);
    };
  }, [dismiss, dismissOnAnchor, element]);

  return createPortal(
    <div
      ref={panel}
      className={className ? `floating-popover ${className}` : "floating-popover"}
      id={dialog?.id}
      role={dialog ? "dialog" : undefined}
      aria-label={dialog?.label}
      tabIndex={-1}
    >
      {children(dismiss)}
    </div>,
    host,
  );
}
