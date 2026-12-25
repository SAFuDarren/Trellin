// SPDX-License-Identifier: Apache-2.0
import type { Camera, CanvasPoint } from "./camera";

/**
 * Explicit state machine for canvas pointer and keyboard interactions (#223).
 *
 * State transitions:
 * - `idle` → `panning` (POINTER_PAN_START) | `dragging` (POINTER_DRAG_START) | `linking` (LINK_START) | `linkSelected` (LINK_SELECT)
 * - `panning` → `idle` (POINTER_UP / POINTER_CANCEL / ESCAPE)
 * - `dragging` → `dragging` (POINTER_MOVE marks moved=true) | `idle` (POINTER_UP / POINTER_CANCEL / ESCAPE)
 * - `linking` → `linking` (LINK_POINTER_MOVE) | `idle` (POINTER_UP / POINTER_CANCEL / ESCAPE / LINK_CLEAR)
 * - `linkSelected` → `idle` (ESCAPE / LINK_CLEAR) | `linkSelected` (LINK_SELECT) | `panning` | `dragging` | `linking`
 */
export type CanvasInteractionState =
  | { kind: "idle" }
  | { kind: "panning"; pointerId: number; start: CanvasPoint; origin: Camera }
  | {
      kind: "dragging";
      pointerId: number;
      itemId: string;
      itemKind: "claim" | "idea" | "node";
      start: CanvasPoint;
      origin: CanvasPoint;
      moved: boolean;
    }
  | { kind: "linking"; sourceId: string; pointerId?: number; client?: CanvasPoint }
  | { kind: "linkSelected"; linkKey: string };

export type CanvasInteractionEvent =
  | { type: "POINTER_PAN_START"; pointerId: number; start: CanvasPoint; origin: Camera }
  | {
      type: "POINTER_DRAG_START";
      pointerId: number;
      itemId: string;
      itemKind: "claim" | "idea" | "node";
      start: CanvasPoint;
      origin: CanvasPoint;
    }
  | { type: "POINTER_MOVE"; pointerId: number; client: CanvasPoint; threshold?: number }
  | { type: "POINTER_UP"; pointerId: number }
  | { type: "POINTER_CANCEL"; pointerId?: number }
  | { type: "LINK_START"; sourceId: string; pointerId?: number; client?: CanvasPoint }
  | { type: "LINK_POINTER_MOVE"; pointerId: number; client: CanvasPoint }
  | { type: "LINK_SELECT"; linkKey: string }
  | { type: "LINK_CLEAR" }
  | { type: "ESCAPE" }
  | { type: "RESET" };

export const INITIAL_CANVAS_INTERACTION: CanvasInteractionState = { kind: "idle" };

function movedPast(start: CanvasPoint, current: CanvasPoint, threshold = 3): boolean {
  return Math.hypot(current.x - start.x, current.y - start.y) >= threshold;
}

export function canvasInteractionReducer(
  state: CanvasInteractionState,
  event: CanvasInteractionEvent,
): CanvasInteractionState {
  switch (event.type) {
    case "RESET":
    case "ESCAPE":
      return INITIAL_CANVAS_INTERACTION;
    case "LINK_CLEAR":
      return state.kind === "linking" || state.kind === "linkSelected" ? INITIAL_CANVAS_INTERACTION : state;
    case "POINTER_PAN_START":
      if (state.kind === "panning" || state.kind === "dragging" || state.kind === "linking") return state;
      return { kind: "panning", pointerId: event.pointerId, start: event.start, origin: event.origin };
    case "POINTER_DRAG_START":
      if (state.kind === "panning" || state.kind === "dragging" || state.kind === "linking") return state;
      return {
        kind: "dragging",
        pointerId: event.pointerId,
        itemId: event.itemId,
        itemKind: event.itemKind,
        start: event.start,
        origin: event.origin,
        moved: false,
      };
    case "POINTER_MOVE":
      if (state.kind === "dragging" && state.pointerId === event.pointerId && !state.moved) {
        if (movedPast(state.start, event.client, event.threshold)) return { ...state, moved: true };
      }
      if (state.kind === "linking" && state.pointerId === event.pointerId) {
        return { ...state, client: event.client };
      }
      return state;
    case "LINK_START":
      if (state.kind === "panning" || state.kind === "dragging") return state;
      return { kind: "linking", sourceId: event.sourceId, pointerId: event.pointerId, client: event.client };
    case "LINK_POINTER_MOVE":
      if (state.kind !== "linking" || state.pointerId !== event.pointerId) return state;
      return { ...state, client: event.client };
    case "LINK_SELECT":
      if (state.kind === "panning" || state.kind === "dragging" || state.kind === "linking") return state;
      return { kind: "linkSelected", linkKey: event.linkKey };
    case "POINTER_UP":
      if (state.kind === "panning" && state.pointerId === event.pointerId) return INITIAL_CANVAS_INTERACTION;
      if (state.kind === "dragging" && state.pointerId === event.pointerId) return INITIAL_CANVAS_INTERACTION;
      if (state.kind === "linking" && state.pointerId === event.pointerId) return INITIAL_CANVAS_INTERACTION;
      return state;
    case "POINTER_CANCEL":
      if (state.kind === "panning" || state.kind === "dragging" || state.kind === "linking") {
        if (event.pointerId === undefined || state.pointerId === event.pointerId) {
          return INITIAL_CANVAS_INTERACTION;
        }
      }
      return state;
  }
}

export const isCanvasPanning = (state: CanvasInteractionState): boolean => state.kind === "panning";
export const isCanvasDragging = (state: CanvasInteractionState): boolean => state.kind === "dragging";
export const isCanvasLinking = (state: CanvasInteractionState): boolean => state.kind === "linking";
export const isCanvasLinkSelected = (state: CanvasInteractionState): boolean => state.kind === "linkSelected";
