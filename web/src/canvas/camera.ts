// SPDX-License-Identifier: Apache-2.0

export type Camera = { x: number; y: number; k: number };
export type CanvasPoint = { x: number; y: number };
export type CanvasSize = { width: number; height: number };
export type CanvasRect = { x: number; y: number; width: number; height: number };

export const DEFAULT_MAX_SCALE = 2.5;
export const DEFAULT_MIN_SCALE = 0.25;
export const KEYBOARD_ZOOM_STEP = 1.2;
export const KEYBOARD_PAN_STEP = 48;

export function clampScale(value: number, minScale: number, maxScale = DEFAULT_MAX_SCALE): number {
  return Math.max(minScale, Math.min(maxScale, value));
}

export function wheelZoomFactor(deltaY: number): number {
  return Math.exp(-deltaY * 0.01);
}

export function isPinchWheel(event: Pick<WheelEvent, "ctrlKey" | "metaKey">): boolean {
  return event.ctrlKey || event.metaKey;
}

/** Zoom around `center` in viewport coordinates while keeping that world point fixed. */
export function zoomCameraAt(
  camera: Camera,
  factor: number,
  center: CanvasPoint,
  minScale: number,
  maxScale = DEFAULT_MAX_SCALE,
): Camera {
  const k = clampScale(camera.k * factor, minScale, maxScale);
  return {
    x: center.x - ((center.x - camera.x) * k) / camera.k,
    y: center.y - ((center.y - camera.y) * k) / camera.k,
    k,
  };
}

export function panCamera(camera: Camera, dx: number, dy: number): Camera {
  return { ...camera, x: camera.x + dx, y: camera.y + dy };
}

export function panCameraFromOrigin(
  origin: Camera,
  startX: number,
  startY: number,
  clientX: number,
  clientY: number,
): Camera {
  return {
    ...origin,
    x: origin.x + (clientX - startX),
    y: origin.y + (clientY - startY),
  };
}

export function worldToScreen(camera: Camera, point: CanvasPoint): CanvasPoint {
  return {
    x: camera.x + point.x * camera.k,
    y: camera.y + point.y * camera.k,
  };
}

export function screenToWorld(camera: Camera, point: CanvasPoint): CanvasPoint {
  return {
    x: (point.x - camera.x) / camera.k,
    y: (point.y - camera.y) / camera.k,
  };
}

export function scaledDimension(camera: Camera, value: number): number {
  return value * camera.k;
}

export function inverseScale(camera: Camera): number {
  return 1 / camera.k;
}

export function cameraTransform(camera: Camera): string {
  return `translate(${camera.x}px, ${camera.y}px) scale(${camera.k})`;
}

export function worldRectToScreen(camera: Camera, rect: CanvasRect) {
  const topLeft = worldToScreen(camera, { x: rect.x, y: rect.y });
  const w = rect.width * camera.k;
  const h = rect.height * camera.k;
  return {
    x: topLeft.x,
    y: topLeft.y,
    w,
    h,
    left: topLeft.x,
    top: topLeft.y,
    right: topLeft.x + w,
    bottom: topLeft.y + h,
  };
}

/** Shift camera so `nextPoint` stays visually pinned at the same screen location as `previousPoint`. */
export function anchorCamera(camera: Camera, previousPoint: CanvasPoint, nextPoint: CanvasPoint): Camera {
  return {
    ...camera,
    x: camera.x + (previousPoint.x - nextPoint.x) * camera.k,
    y: camera.y + (previousPoint.y - nextPoint.y) * camera.k,
  };
}

/** Translate a screen-space pointer delta into an updated world-space point. */
export function dragWorldPoint(
  origin: CanvasPoint,
  startClient: CanvasPoint,
  currentClient: CanvasPoint,
  camera: Camera,
): CanvasPoint {
  return {
    x: origin.x + (currentClient.x - startClient.x) / camera.k,
    y: origin.y + (currentClient.y - startClient.y) / camera.k,
  };
}

/** Clamp a zoomed camera so the selected card remains within viewport bounds when smaller than the viewport. */
export function clampCardInViewport(
  camera: Camera,
  point: CanvasPoint,
  card: CanvasSize,
  viewport: CanvasSize,
): Camera {
  const cardX = Math.max(0, viewport.width - card.width * camera.k);
  const cardY = Math.max(0, viewport.height - card.height * camera.k);
  return {
    ...camera,
    x: Math.max(0, Math.min(cardX, camera.x + point.x * camera.k)) - point.x * camera.k,
    y: Math.max(0, Math.min(cardY, camera.y + point.y * camera.k)) - point.y * camera.k,
  };
}

export function visibleOffset(offset: number, start: number, extent: number, available: number): number {
  if (extent > available) return (available - extent) / 2 - start || 0;
  return Math.max(-start, Math.min(offset, available - start - extent)) || 0;
}

export function panDeltaForArrowKey(key: string, step = KEYBOARD_PAN_STEP): [number, number] | null {
  switch (key) {
    case "ArrowLeft":
      return [step, 0];
    case "ArrowRight":
      return [-step, 0];
    case "ArrowUp":
      return [0, step];
    case "ArrowDown":
      return [0, -step];
    default:
      return null;
  }
}
