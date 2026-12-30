import { Button } from "../ui/Button";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { atlasShape, ATLAS_COLOURS } from "../workbench/atlas";
import { summarize } from "../workbench/text";
import type { AtlasClaim } from "../workbench/types";
import type { AtlasBox } from "../workbench/useLayout";

const ATLAS_MIN_WIDTH = 110;
const ATLAS_INTERACTIVE_EXTRA = 76;

function atlasMaximumWidth(stageWidth: number) {
  return stageWidth ? Math.max(ATLAS_MIN_WIDTH, Math.min(420, stageWidth - 24)) : 420;
}

export function atlasBoxHeight(width: number, interactive = false): number {
  // The project map keeps the legend visible, including space for a scrollbar and a wrapped caption.
  return Math.ceil(interactive ? (width * 3) / 4 + ATLAS_INTERACTIVE_EXTRA : width * 0.95);
}

export function atlasPlacement(stored: AtlasBox | null, width: number, height: number, interactive = false): AtlasBox {
  // Keep the proof overview compact on narrow graphs. The project legend needs room for its controls.
  const base =
    stored ??
    (!interactive && width && width < 640
      ? { x: 12, y: Math.max(56, height - 128), w: 124 }
      : { x: 18, y: 14, w: 186 });
  const w = Math.round(Math.max(ATLAS_MIN_WIDTH, Math.min(atlasMaximumWidth(width), base.w)));
  if (!width || !height) return { ...base, w };
  const tall = atlasBoxHeight(w, interactive);
  return {
    w,
    x: Math.round(Math.max(0, Math.min(width - w, base.x))),
    y: Math.round(Math.max(0, Math.min(height - Math.min(tall, height), base.y))),
  };
}

export type StageRect = { x: number; y: number; w: number; h: number; selected?: boolean };
export type StageArea = { x: number; y: number; w: number; h: number };

const ATLAS_MARGIN = { x: 18, y: 14 };
const ATLAS_RESERVE_GAP = 10;

function overlapArea(a: StageRect, b: StageRect) {
  const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
  const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
  return w > 0 && h > 0 ? w * h : 0;
}

// Where the project map overview opens when the researcher has not placed it yet:
// the position that covers the least of the visible claim cards, never the
// selected one if another position avoids it. Narrow maps open the compact overview.
// Uses the full interactive height (including the legend bar, which stays visible
// even on compact overviews in workbench-graph.css).
export function atlasOpeningFit(
  width: number,
  height: number,
  cards: StageRect[],
): { box: AtlasBox; overlaps: boolean } {
  const w = width < 640 ? 124 : 186;
  const tall = atlasBoxHeight(w, true);
  const bottom = Math.max(0, height - tall);
  const right = Math.max(0, width - w - ATLAS_MARGIN.x);
  const middle = Math.max(0, (width - w) / 2);
  const positions = [
    { x: ATLAS_MARGIN.x, y: ATLAS_MARGIN.y },
    { x: right, y: ATLAS_MARGIN.y },
    { x: ATLAS_MARGIN.x, y: bottom },
    { x: right, y: bottom },
    { x: middle, y: ATLAS_MARGIN.y },
    { x: middle, y: bottom },
  ];
  let best = positions[0]!;
  let least = Infinity;
  for (const position of positions) {
    const candidate = atlasPlacement({ ...position, w }, width, height, true);
    const area = cards.reduce(
      (sum, card) =>
        sum +
        overlapArea({ x: candidate.x, y: candidate.y, w: candidate.w, h: tall }, card) * (card.selected ? 100 : 1),
      0,
    );
    if (area < least) {
      best = candidate;
      least = area;
    }
  }
  return { box: atlasPlacement({ ...best, w }, width, height, true), overlaps: least > 0 };
}

export function atlasOpening(width: number, height: number, cards: StageRect[]): AtlasBox {
  return atlasOpeningFit(width, height, cards).box;
}

// When no corner is free at the current zoom (e.g. a 640×460 window), reserve a
// strip for the compact overview on whichever side (right or bottom) leaves the
// larger uniform fit scale for the cards (#154).
export function atlasReservedFit(
  stageWidth: number,
  stageHeight: number,
  cards: StageRect[],
): { area: StageArea; box: AtlasBox } {
  const w = stageWidth < 640 ? 124 : 186;
  const h = atlasBoxHeight(w, true);
  const rightBox = atlasPlacement(
    { x: stageWidth - w - ATLAS_MARGIN.x, y: ATLAS_MARGIN.y, w },
    stageWidth,
    stageHeight,
    true,
  );
  const bottomBox = atlasPlacement(
    { x: stageWidth - w - ATLAS_MARGIN.x, y: stageHeight - h - ATLAS_MARGIN.y, w },
    stageWidth,
    stageHeight,
    true,
  );
  const rightArea: StageArea = {
    x: 0,
    y: 0,
    w: Math.max(8, rightBox.x - ATLAS_RESERVE_GAP),
    h: stageHeight,
  };
  const bottomArea: StageArea = {
    x: 0,
    y: 0,
    w: stageWidth,
    h: Math.max(8, bottomBox.y - ATLAS_RESERVE_GAP),
  };
  if (!cards.length) return { area: rightArea, box: rightBox };
  const left = Math.min(...cards.map((card) => card.x));
  const top = Math.min(...cards.map((card) => card.y));
  const spanW = Math.max(1, Math.max(...cards.map((card) => card.x + card.w)) - left);
  const spanH = Math.max(1, Math.max(...cards.map((card) => card.y + card.h)) - top);
  const scaleIn = (area: StageArea) =>
    Math.min(1.15, Math.max(8, area.w - 24) / spanW, Math.max(8, area.h - 48) / spanH);
  return scaleIn(rightArea) >= scaleIn(bottomArea)
    ? { area: rightArea, box: rightBox }
    : { area: bottomArea, box: bottomBox };
}

export function AtlasMap({
  claims,
  claimId,
  box,
  stageWidth,
  onBox,
  onSelectClaim,
}: {
  claims: AtlasClaim[];
  claimId: string | null;
  box: AtlasBox;
  stageWidth: number;
  onBox: (box: AtlasBox, persist: boolean) => void;
  onSelectClaim?: (id: string) => void;
}) {
  const { t } = useTranslation();
  const shape = useMemo(() => atlasShape(claims, claimId), [claims, claimId]);
  const [moving, setMoving] = useState(false);
  const drag = (event: React.PointerEvent<HTMLElement>, mode: "move" | "resize") => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const target = event.currentTarget;
    const start = { x: event.clientX, y: event.clientY, box };
    let latest = box;
    target.setPointerCapture(event.pointerId);
    setMoving(true);
    const move = (moveEvent: PointerEvent) => {
      const dx = moveEvent.clientX - start.x;
      const dy = moveEvent.clientY - start.y;
      latest =
        mode === "move"
          ? { ...start.box, x: start.box.x + dx, y: start.box.y + dy }
          : { ...start.box, w: start.box.w + Math.max(dx, (dy * 4) / 3) };
      onBox(latest, false);
    };
    const stop = () => {
      target.removeEventListener("pointermove", move);
      target.removeEventListener("pointerup", stop);
      target.removeEventListener("pointercancel", stop);
      setMoving(false);
      onBox(latest, true);
    };
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerup", stop);
    target.addEventListener("pointercancel", stop);
  };
  const onResizeKey = (event: React.KeyboardEvent) => {
    const step = event.shiftKey ? 48 : 16;
    const change = ({ ArrowRight: step, ArrowDown: step, ArrowLeft: -step, ArrowUp: -step } as Record<string, number>)[
      event.key
    ];
    if (change === undefined) return;
    event.preventDefault();
    onBox({ ...box, w: box.w + change }, true);
  };
  return (
    <figure
      className="atlas"
      data-small={String(box.w < 160)}
      data-moving={moving ? "true" : undefined}
      data-interactive={onSelectClaim ? "true" : undefined}
      style={{ "--atlas-x": `${box.x}px`, "--atlas-y": `${box.y}px`, "--atlas-w": `${box.w}px` } as React.CSSProperties}
    >
      <figcaption title={t("atlas.move")} onPointerDown={(event) => drag(event, "move")}>
        <span>{t("atlas.title")}</span>
        <span>{t("atlas.nodes", { count: shape.nodeCount })}</span>
      </figcaption>
      <svg viewBox="0 0 200 150" role="img" aria-label={t("atlas.label")}>
        {shape.groups.map((group) => {
          const colour = group.index < ATLAS_COLOURS ? `var(--cat-${group.index + 1})` : "var(--edge-soft)";
          return (
            <g
              key={group.claimId}
              className={group.current ? "current" : ""}
              stroke={colour}
              fill={colour}
              opacity={group.current ? undefined : 0.45}
            >
              {group.lines.map(([x1, y1, x2, y2], position) => (
                <line
                  key={`l${position}`}
                  x1={x1.toFixed(1)}
                  y1={y1.toFixed(1)}
                  x2={x2.toFixed(1)}
                  y2={y2.toFixed(1)}
                />
              ))}
              {group.dots.map(([cx, cy, r], position) => (
                <circle key={`d${position}`} cx={cx.toFixed(1)} cy={cy.toFixed(1)} r={r} stroke="none" />
              ))}
            </g>
          );
        })}
        <circle cx={100} cy={75} r={2.6} fill="var(--ink)" stroke="none" />
        {shape.here && <circle cx={shape.here.x.toFixed(1)} cy={shape.here.y.toFixed(1)} r={11} className="here" />}
      </svg>
      <div className="atlas-keys">
        {shape.keys.map((key) => {
          const title = key.title || t("atlas.untitled");
          const content = (
            <>
              <i aria-hidden="true" />
              {summarize(title, 5).replace(" …", "…")}
            </>
          );
          const style = { "--c": `var(--cat-${key.index + 1})` } as React.CSSProperties;
          return onSelectClaim ? (
            <Button
              unstyled
              key={key.claimId}
              type="button"
              aria-label={title}
              aria-pressed={key.current}
              title={title}
              style={style}
              onClick={() => onSelectClaim(key.claimId)}
            >
              {content}
            </Button>
          ) : (
            <span key={key.claimId} data-current={String(key.current)} title={title} style={style}>
              {content}
            </span>
          );
        })}
        {shape.more > 0 && <span>+{shape.more}</span>}
      </div>
      <span
        className="atlas-resize"
        role="separator"
        tabIndex={0}
        aria-valuemin={ATLAS_MIN_WIDTH}
        aria-valuemax={atlasMaximumWidth(stageWidth)}
        aria-valuenow={box.w}
        aria-label={t("atlas.resize")}
        title={t("atlas.resize")}
        onPointerDown={(event) => drag(event, "resize")}
        onKeyDown={onResizeKey}
      />
    </figure>
  );
}
