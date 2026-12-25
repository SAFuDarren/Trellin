// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import {
  INITIAL_CANVAS_INTERACTION,
  canvasInteractionReducer,
  isCanvasDragging,
  isCanvasLinkSelected,
  isCanvasLinking,
  isCanvasPanning,
} from "./interaction";

describe("canvas interaction state machine (#223)", () => {
  it("handles panning start, release, cancel, and Escape", () => {
    const panning = canvasInteractionReducer(INITIAL_CANVAS_INTERACTION, {
      type: "POINTER_PAN_START",
      pointerId: 1,
      start: { x: 10, y: 10 },
      origin: { x: 0, y: 0, k: 1 },
    });
    expect(isCanvasPanning(panning)).toBe(true);

    // Mismatched pointer up does not stop active pan.
    expect(canvasInteractionReducer(panning, { type: "POINTER_UP", pointerId: 2 })).toEqual(panning);
    expect(canvasInteractionReducer(panning, { type: "POINTER_UP", pointerId: 1 })).toEqual(INITIAL_CANVAS_INTERACTION);
    expect(canvasInteractionReducer(panning, { type: "POINTER_CANCEL", pointerId: 1 })).toEqual(
      INITIAL_CANVAS_INTERACTION,
    );
    expect(canvasInteractionReducer(panning, { type: "ESCAPE" })).toEqual(INITIAL_CANVAS_INTERACTION);
  });

  it("tracks drag movement threshold and ignores competing gestures", () => {
    const dragging = canvasInteractionReducer(INITIAL_CANVAS_INTERACTION, {
      type: "POINTER_DRAG_START",
      pointerId: 7,
      itemId: "claim-1",
      itemKind: "claim",
      start: { x: 0, y: 0 },
      origin: { x: 100, y: 200 },
    });
    expect(isCanvasDragging(dragging)).toBe(true);
    expect(dragging.kind === "dragging" && dragging.moved).toBe(false);

    // Competing pan or link start cannot hijack active drag.
    expect(
      canvasInteractionReducer(dragging, {
        type: "POINTER_PAN_START",
        pointerId: 8,
        start: { x: 0, y: 0 },
        origin: { x: 0, y: 0, k: 1 },
      }),
    ).toEqual(dragging);
    expect(canvasInteractionReducer(dragging, { type: "LINK_START", sourceId: "claim-1" })).toEqual(dragging);

    const smallMove = canvasInteractionReducer(dragging, {
      type: "POINTER_MOVE",
      pointerId: 7,
      client: { x: 1, y: 1 },
    });
    expect(smallMove.kind === "dragging" && smallMove.moved).toBe(false);

    const realMove = canvasInteractionReducer(smallMove, {
      type: "POINTER_MOVE",
      pointerId: 7,
      client: { x: 10, y: 0 },
    });
    expect(realMove.kind === "dragging" && realMove.moved).toBe(true);
    expect(canvasInteractionReducer(realMove, { type: "ESCAPE" })).toEqual(INITIAL_CANVAS_INTERACTION);
  });

  it("handles linking and linkSelected states with Escape and LINK_CLEAR", () => {
    const linking = canvasInteractionReducer(INITIAL_CANVAS_INTERACTION, {
      type: "LINK_START",
      sourceId: "a",
      pointerId: 3,
      client: { x: 10, y: 20 },
    });
    expect(isCanvasLinking(linking)).toBe(true);
    const moved = canvasInteractionReducer(linking, {
      type: "LINK_POINTER_MOVE",
      pointerId: 3,
      client: { x: 50, y: 60 },
    });
    expect(moved.kind === "linking" && moved.client).toEqual({ x: 50, y: 60 });
    expect(canvasInteractionReducer(moved, { type: "LINK_CLEAR" })).toEqual(INITIAL_CANVAS_INTERACTION);

    const selected = canvasInteractionReducer(INITIAL_CANVAS_INTERACTION, {
      type: "LINK_SELECT",
      linkKey: "a->b",
    });
    expect(isCanvasLinkSelected(selected)).toBe(true);
    expect(canvasInteractionReducer(selected, { type: "ESCAPE" })).toEqual(INITIAL_CANVAS_INTERACTION);
  });
});
