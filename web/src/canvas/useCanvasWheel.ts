// SPDX-License-Identifier: Apache-2.0
import { useEffect, useRef, type RefObject } from "react";
import { isPinchWheel, wheelZoomFactor, type CanvasPoint } from "./camera";

export type CanvasWheelOptions = {
  /** Return true when the wheel event belongs to a nested control (e.g. an overview minimap) or active drag. */
  shouldIgnore?: (event: WheelEvent) => boolean;
  /** When false, plain vertical wheel events bubble to scroll the outer container instead of panning. */
  captureVerticalPan?: boolean;
  onZoom: (factor: number, center: CanvasPoint) => void;
  onPan: (dx: number, dy: number) => void;
};

/**
 * Shared non-passive wheel & pinch listener for every canvas stage (#223).
 * Centralizing it inside `src/canvas/` keeps zoom/pan handling consistent and lint-enforced.
 */
export function useCanvasWheel(stageRef: RefObject<HTMLElement | null>, options: CanvasWheelOptions): void {
  const latest = useRef(options);
  latest.current = options;

  useEffect(() => {
    const element = stageRef.current;
    if (!element) return;
    const handleWheel = (event: WheelEvent) => {
      const current = latest.current;
      const zooming = isPinchWheel(event);
      const captureVertical = current.captureVerticalPan ?? true;
      if (!captureVertical && !zooming && !event.shiftKey && Math.abs(event.deltaY) >= Math.abs(event.deltaX)) {
        return;
      }
      if (current.shouldIgnore?.(event)) return;
      event.preventDefault();
      if (zooming) {
        const bounds = element.getBoundingClientRect();
        current.onZoom(wheelZoomFactor(event.deltaY), {
          x: event.clientX - bounds.left,
          y: event.clientY - bounds.top,
        });
      } else {
        current.onPan(-event.deltaX, -event.deltaY);
      }
    };
    element.addEventListener("wheel", handleWheel, { passive: false });
    return () => element.removeEventListener("wheel", handleWheel);
  }, [stageRef]);
}
