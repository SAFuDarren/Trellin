// SPDX-License-Identifier: Apache-2.0
import type { KeyboardEvent, ReactNode, Ref, RefObject } from "react";

export type Placement = "bottom-start" | "bottom-end" | "top-start" | "top-end";
export type Dismiss = (restoreFocus?: boolean) => void;
export type Point = { x: number; y: number };
export type Edge = "first" | "last";

export type ContextMenuAnchor = { element: HTMLButtonElement; point?: Point };

export type FloatingTrigger = {
  label: string;
  trigger?: ReactNode;
  triggerClassName?: string;
  triggerTitle?: string;
  className?: string;
  placement?: Placement;
  keepVisible?: RefObject<HTMLElement | null>;
  triggerId?: string;
  triggerRef?: Ref<HTMLButtonElement>;
  disabled?: boolean;
  dataCurrent?: boolean;
  onOpenChange?: (open: boolean) => void;
};

export type FloatingOption = {
  id: string;
  label: string;
  detail?: string;
  icon?: ReactNode;
  searchText?: string;
  matchText?: string;
  disabled?: boolean;
  destructive?: boolean;
  shortcut?: string;
  count?: number;
  current?: boolean;
  onSelect?: () => void;
  href?: string;
};

export type FloatingGroup = {
  label?: string;
  options: FloatingOption[];
  /** Options in this group toggle independently, so `current` marks each as checked rather than chosen. */
  multiple?: boolean;
};

export function positionPanel(
  trigger: HTMLElement,
  panel: HTMLElement,
  placement: Placement,
  keepVisible: HTMLElement | null | undefined,
  point?: Point,
) {
  const margin = 8;
  const gap = 5;
  const viewport = window.visualViewport;
  const top = viewport?.offsetTop ?? 0;
  const left = viewport?.offsetLeft ?? 0;
  const right = left + (viewport?.width ?? document.documentElement.clientWidth);
  const bottom = top + (viewport?.height ?? document.documentElement.clientHeight);
  const anchor = point
    ? { left: point.x, right: point.x, top: point.y, bottom: point.y }
    : trigger.getBoundingClientRect();
  const protectedArea = keepVisible?.getBoundingClientRect();
  const topEdge = Math.min(anchor.top, protectedArea?.top ?? anchor.top);
  const bottomEdge = Math.max(anchor.bottom, protectedArea?.bottom ?? anchor.bottom);
  const above = Math.max(0, topEdge - top - margin - gap);
  const below = Math.max(0, bottom - bottomEdge - margin - gap);
  const prefersTop = placement.startsWith("top");
  const preferred = prefersTop ? above : below;
  const alternative = prefersTop ? below : above;
  const useTop = (panel.scrollHeight <= preferred || preferred >= alternative) === prefersTop;
  panel.style.maxWidth = `${Math.max(0, right - left - 2 * margin)}px`;
  panel.style.setProperty("--floating-space", `${useTop ? above : below}px`);

  // Layout sizes exclude the entrance animation's translation.
  const x = placement.endsWith("end") ? anchor.right - panel.offsetWidth : anchor.left;
  const y = useTop ? topEdge - panel.offsetHeight - gap : bottomEdge + gap;
  panel.style.left = `${Math.max(left + margin, Math.min(x, right - panel.offsetWidth - margin))}px`;
  panel.style.top = `${Math.max(top + margin, Math.min(y, bottom - panel.offsetHeight - margin))}px`;
}

export function fold(text: string) {
  return text.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase();
}

export function shortcutOption(event: KeyboardEvent, options: FloatingOption[]) {
  if (event.defaultPrevented || event.repeat || !event.altKey || event.ctrlKey || event.metaKey || event.shiftKey)
    return;
  // Option-letter combinations may produce a symbol rather than a letter on macOS.
  const letter = /^Key[A-Z]$/.test(event.code) ? event.code.slice(3) : event.key.toUpperCase();
  return options.find((option) => option.onSelect && option.shortcut === `Alt+${letter}`);
}
