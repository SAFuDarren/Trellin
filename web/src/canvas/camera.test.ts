// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import {
  anchorCamera,
  clampCardInViewport,
  dragWorldPoint,
  panCamera,
  panDeltaForArrowKey,
  screenToWorld,
  visibleOffset,
  wheelZoomFactor,
  worldRectToScreen,
  worldToScreen,
  zoomCameraAt,
} from "./camera";

describe("canvas camera math (#223)", () => {
  it("keeps the zoom anchor point fixed in screen space", () => {
    const start = { x: 40, y: -20, k: 1 };
    const center = { x: 320, y: 200 };
    const worldBefore = screenToWorld(start, center);
    const zoomed = zoomCameraAt(start, 1.5, center, 0.25, 2.5);
    const worldAfter = screenToWorld(zoomed, center);

    expect(zoomed.k).toBeCloseTo(1.5);
    expect(worldAfter.x).toBeCloseTo(worldBefore.x, 6);
    expect(worldAfter.y).toBeCloseTo(worldBefore.y, 6);
    expect(worldToScreen(zoomed, worldBefore).x).toBeCloseTo(center.x, 6);
    expect(worldToScreen(zoomed, worldBefore).y).toBeCloseTo(center.y, 6);
  });

  it("clamps zoom scale to configured min and max bounds", () => {
    const start = { x: 0, y: 0, k: 1 };
    expect(zoomCameraAt(start, 100, { x: 0, y: 0 }, 0.3, 2.5).k).toBe(2.5);
    expect(zoomCameraAt(start, 0.01, { x: 0, y: 0 }, 0.3, 2.5).k).toBe(0.3);
    expect(wheelZoomFactor(0)).toBe(1);
    expect(wheelZoomFactor(-100)).toBeGreaterThan(1);
    expect(wheelZoomFactor(100)).toBeLessThan(1);
  });

  it("maps rects, anchor shifts, drag deltas, and arrow keys accurately", () => {
    const camera = { x: 10, y: 20, k: 2 };
    expect(worldRectToScreen(camera, { x: 5, y: 10, width: 100, height: 50 })).toEqual({
      x: 20,
      y: 40,
      w: 200,
      h: 100,
      left: 20,
      top: 40,
      right: 220,
      bottom: 140,
    });
    expect(anchorCamera(camera, { x: 10, y: 10 }, { x: 15, y: 7 })).toEqual({ x: 0, y: 26, k: 2 });
    expect(dragWorldPoint({ x: 10, y: 20 }, { x: 100, y: 100 }, { x: 140, y: 120 }, camera)).toEqual({
      x: 30,
      y: 30,
    });
    expect(panCamera(camera, 5, -5)).toEqual({ x: 15, y: 15, k: 2 });
    expect(panDeltaForArrowKey("ArrowLeft", 48)).toEqual([48, 0]);
    expect(panDeltaForArrowKey("ArrowDown", 48)).toEqual([0, -48]);
    expect(panDeltaForArrowKey("x", 48)).toBeNull();
  });

  it("clamps visible offsets and card positions inside viewports", () => {
    expect(visibleOffset(100, 0, 200, 500)).toBe(100);
    expect(visibleOffset(400, 0, 200, 500)).toBe(300);
    expect(visibleOffset(-50, 0, 200, 500)).toBe(0);
    expect(visibleOffset(0, 100, 800, 500)).toBe(-250);

    const clamped = clampCardInViewport(
      { x: -1000, y: -1000, k: 1 },
      { x: 50, y: 50 },
      { width: 100, height: 60 },
      {
        width: 400,
        height: 300,
      },
    );
    expect(clamped.x + 50).toBe(0);
    expect(clamped.y + 50).toBe(0);
  });
});
