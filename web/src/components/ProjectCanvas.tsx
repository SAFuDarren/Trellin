import { CanvasWorkResults } from "../pages/WorkResultsPage";
import { peekResultsReturn } from "../shell/resultsReturn";
import {
  DEFAULT_MIN_SCALE,
  cameraTransform,
  dragWorldPoint,
  inverseScale,
  panCamera,
  scaledDimension,
  screenToWorld,
  useCanvasWheel,
  visibleOffset,
  worldRectToScreen,
  worldToScreen,
  zoomCameraAt,
} from "../canvas";
import { CanvasZoom } from "./CanvasZoom";
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";
import { statusText } from "../workbench/text";
import { Button } from "../ui/Button";
import { StatusMark } from "../ui/StatusMark";
import {
  isDirectedResearchLink,
  LINK_RELATIONS,
  sameResearchLink,
  useProjectCanvasDispatch,
  useProjectCanvasFoundations,
  useProjectCanvasIntake,
  type CanvasIdea,
  type LinkRelation,
  type ProjectCanvasLayout,
  type ProjectCanvasOperation,
  type ProjectClaim,
  type ResearchLink,
} from "../api/projectCanvas";
import { ProjectCanvasDispatch, summarizeDispatchByClaim } from "./ProjectCanvasDispatch";
import { squadRunHref } from "../shell/route";
import { formatShortcut, SHORTCUTS } from "../shortcuts";
import { graphAction } from "../workbench/actions";
import type { ClaimProgress } from "../workbench/claimProgress";
import { domainOption } from "../workbench/domains";
import type { Point } from "../workbench/graph";
import {
  CANVAS_CARD_HEIGHT as HEIGHT,
  CANVAS_CARD_WIDTH as WIDTH,
  layoutProjectCanvasClaims,
} from "../workbench/projectCanvasLayout";
import { nodeTitle } from "../workbench/text";
import type { AtlasClaim } from "../workbench/types";
import type { AtlasBox } from "../workbench/useLayout";
import { AtlasMap, atlasOpeningFit, atlasPlacement, atlasReservedFit, type StageArea } from "./AtlasMap";
import { ClaimProgressSummary, claimProgressText } from "./ClaimProgress";
import {
  ContextMenu,
  contextMenuProps,
  Menu,
  Picker,
  type ContextMenuAnchor,
  type FloatingGroup,
  type FloatingOption,
} from "./FloatingControls";
import { Chevron, WorkbenchIcon } from "./Icons";
import { IconHint } from "./IconHint";
import { ProjectCanvasFoundationCard } from "./ProjectCanvasFoundationCard";
import { placeProjectCanvasIntake, ProjectCanvasIntakeCard } from "./ProjectCanvasIntake";
import { placeProjectCanvasFoundations } from "./projectCanvasFoundationLayout";
import "../styles/project-canvas.css";

type Camera = Point & { k: number };
type Gesture = { pointer: number; start: Point; origin: Point; moved: boolean; id?: string; kind?: "claim" | "idea" };
type Preview = { id: string; point: Point; kind?: "claim" | "idea" };
type KeyboardMove = Preview & { origin: Point };
type LinkGesture = { pointer: number; handle: HTMLButtonElement; source: string; client: Point };

const BOUND = 1_000_000;
const DOUBLE_CLICK_MS = 400;
const LINK_DETAIL_HEIGHT = 38;
const IDEA_WIDTH = 224;
const IDEA_HEIGHT = 112;
const MIN_REVEAL_SCALE = 0.6;
const MIN_NEIGHBOUR_SCALE = 0.45;
const NO_IDEA_POSITIONS: ReadonlyMap<string, Point> = new Map();
const directions: Record<string, [number, number]> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};

function coordinate(value: number) {
  return Math.round(Math.max(-BOUND, Math.min(BOUND, value)));
}

function connectBoxes(a: Point, aw: number, ah: number, b: Point, bw: number, bh: number) {
  const acx = a.x + aw / 2;
  const acy = a.y + ah / 2;
  const bcx = b.x + bw / 2;
  const bcy = b.y + bh / 2;
  const horizontal = Math.abs(acx - bcx) >= Math.abs(acy - bcy);
  if (horizontal) {
    const ax = a.x + (acx < bcx ? aw : 0);
    const bx = b.x + (acx < bcx ? 0 : bw);
    const middle = (ax + bx) / 2;
    return {
      path: `M ${ax} ${acy} C ${middle} ${acy}, ${middle} ${bcy}, ${bx} ${bcy}`,
      start: { x: ax, y: acy },
      end: { x: bx, y: bcy },
      midpoint: { x: middle, y: (acy + bcy) / 2 },
    };
  }
  const ay = a.y + (acy < bcy ? ah : 0);
  const by = b.y + (acy < bcy ? 0 : bh);
  const middle = (ay + by) / 2;
  return {
    path: `M ${acx} ${ay} C ${acx} ${middle}, ${bcx} ${middle}, ${bcx} ${by}`,
    start: { x: acx, y: ay },
    end: { x: bcx, y: by },
    midpoint: { x: (acx + bcx) / 2, y: middle },
  };
}

function connect(a: Point, b: Point) {
  return connectBoxes(a, WIDTH, HEIGHT, b, WIDTH, HEIGHT);
}

function linkPreview(a: Point, b: Point) {
  const middle = a.y + Math.max(20, (b.y - a.y) / 2);
  return `M ${a.x} ${a.y} C ${a.x} ${middle}, ${b.x} ${middle}, ${b.x} ${b.y}`;
}

function placeLinkDetail(
  point: Point,
  viewport: { width: number; height: number },
  cardPositions: Point[],
  camera: Camera,
) {
  const gap = 10;
  const width = Math.min(336, viewport.width - gap * 2);
  const height = LINK_DETAIL_HEIGHT;
  const bottom = viewport.height - gap;
  if (width < 222 || bottom < height + gap * 2) return null;
  const anchor = worldToScreen(camera, point);
  const halfCard = scaledDimension(camera, HEIGHT) / 2;
  const candidates = [
    { left: anchor.x - width / 2, top: anchor.y - height - gap },
    { left: anchor.x - width / 2, top: anchor.y + gap },
    { left: anchor.x - width / 2, top: anchor.y - halfCard - height - gap },
    { left: anchor.x - width / 2, top: anchor.y + halfCard + gap },
    { left: anchor.x + gap, top: anchor.y - height / 2 },
    { left: anchor.x - width - gap, top: anchor.y - height / 2 },
  ];
  const cardBounds = cardPositions.map(({ x, y }) => worldRectToScreen(camera, { x, y, width: WIDTH, height: HEIGHT }));
  for (const candidate of candidates) {
    const left = Math.max(gap, Math.min(viewport.width - width - gap, candidate.left));
    const top = Math.max(gap, Math.min(bottom - height, candidate.top));
    const collides = cardBounds.some(
      (card) => left < card.right && left + width > card.left && top < card.bottom && top + height > card.top,
    );
    if (!collides) return { left, top, width };
  }
  return null;
}

function edgeScroll(value: number, extent: number) {
  const edge = 40;
  if (value < edge) return (edge - value) / edge;
  if (value > extent - edge) return (extent - edge - value) / edge;
  return 0;
}

function zoomCamera(camera: Camera, factor: number, center: Point) {
  return zoomCameraAt(camera, factor, center, Math.min(DEFAULT_MIN_SCALE, camera.k));
}

function revealCamera(point: Point, baseScale: number, width: number, height: number): Camera {
  const readable = Math.min(1, Math.max(8, width - 40) / WIDTH, Math.max(8, height - 72) / HEIGHT);
  const k = baseScale < MIN_REVEAL_SCALE ? readable : baseScale;
  return {
    x: width / 2 - (point.x + WIDTH / 2) * k,
    y: height / 2 - (point.y + HEIGHT / 2) * k,
    k,
  };
}

function MapViewToggle({
  label,
  shortcut,
  pressed,
  onToggle,
  disabled,
  details,
  children,
}: {
  label: string;
  shortcut: string;
  pressed: boolean;
  onToggle: () => void;
  disabled?: boolean;
  details?: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const hint = useId();
  return (
    <span className="map-view-control">
      <Button
        unstyled
        id={details ? "map-details-toggle" : undefined}
        type="button"
        className="button map-view-toggle"
        disabled={disabled}
        aria-label={label}
        aria-describedby={hint}
        aria-keyshortcuts={shortcut}
        aria-pressed={pressed}
        aria-expanded={details ? pressed : undefined}
        aria-controls={details ? "review" : undefined}
        onClick={onToggle}
      >
        {children}
      </Button>
      <span id={hint} className="map-view-hint" role="tooltip">
        {t("common.shortcutHint", { label, shortcut: formatShortcut(shortcut) })}
      </span>
    </span>
  );
}

type Props = {
  session: string;
  workspace?: string;
  claims: ProjectClaim[];
  active?: boolean;
  claimProgress?: ReadonlyMap<string, ClaimProgress>;
  pinCounts?: ReadonlyMap<string, number>;
  selected: string | null;
  onSelect: (id: string, openDetails?: boolean) => void;
  onOpenProof?: (id: string) => void;
  onContextClaim: (id: string | null) => void;
  claimActions: (id: string, link: FloatingOption, move: FloatingOption) => FloatingGroup[];
  status: string;
  detailsOpen: boolean;
  onDetailsChange: (open: boolean) => void;
  atlasClaims: AtlasClaim[] | undefined;
  atlasOpen: boolean;
  atlasBox: AtlasBox | null;
  onToggleAtlas: () => void;
  onAtlasBox: (box: AtlasBox, persist: boolean) => void;
  atlasError?: string;
  layout: ProjectCanvasLayout;
  onLayout: (edit: ProjectCanvasOperation) => void;
  ideas?: readonly CanvasIdea[];
  onMoveIdea?: (id: string, x: number, y: number) => void;
  onSelectIdea?: (idea: CanvasIdea) => void;
  layoutUnavailable?: boolean;
  saving?: boolean;
  /** Shown in place of the canvas while the project has no claims. */
  empty?: React.ReactNode;
};

export function ProjectCanvas({
  session,
  workspace,
  claims,
  active = true,
  claimProgress,
  pinCounts,
  selected,
  onSelect,
  onOpenProof,
  onContextClaim,
  claimActions,
  status,
  detailsOpen,
  onDetailsChange,
  atlasClaims,
  atlasOpen,
  atlasBox,
  onToggleAtlas,
  onAtlasBox,
  atlasError,
  layout,
  onLayout,
  ideas = [],
  onMoveIdea,
  onSelectIdea,
  layoutUnavailable,
  saving,
  empty,
}: Props) {
  const { t } = useTranslation();
  const arrowId = `project-canvas-arrow-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const stage = useRef<HTMLDivElement>(null);
  const nodes = useRef(new Map<string, HTMLButtonElement>());
  const ideaNodes = useRef(new Map<string, HTMLButtonElement>());
  const removingLastLink = useRef(false);
  const movedCamera = useRef(false);
  const gesture = useRef<Gesture | null>(null);
  const draggedCard = useRef<string | null>(null);
  const linkGesture = useRef<LinkGesture | null>(null);
  const proofClick = useRef<string | null>(null);
  const pendingDetails = useRef<{ id: string; timer: number } | null>(null);
  const inspected = useRef<{ id: string; width: number; height: number } | null>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const { width: viewportWidth, height: viewportHeight } = size;
  const [resultsOpen, setResultsOpen] = useState(() => Boolean(peekResultsReturn("canvas")));
  const resultsId = useId();
  const resultsToggle = useRef<HTMLButtonElement>(null);
  const dispatchQuery = useProjectCanvasDispatch(session, active);
  const dispatchRuns = useMemo(
    () => (dispatchQuery.data?.available ? dispatchQuery.data.runs : []),
    [dispatchQuery.data],
  );
  const dispatchByClaim = useMemo(() => summarizeDispatchByClaim(dispatchRuns), [dispatchRuns]);
  const [dispatchOpen, setDispatchOpen] = useState(false);
  const dispatchId = useId();
  const dispatchToggle = useRef<HTMLButtonElement>(null);
  const [camera, setCamera] = useState<Camera>({ x: 0, y: 0, k: 1 });
  const unfittedCamera = useRef(camera);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [keyboardMove, setKeyboardMove] = useState<KeyboardMove | null>(null);
  const [panning, setPanning] = useState(false);
  const [contextTarget, setContextTarget] = useState<{ id: string; anchor: ContextMenuAnchor } | null>(null);
  const [linkSource, setLinkSource] = useState<string | null>(null);
  const [linkNotice, setLinkNotice] = useState("");
  const [linkClient, setLinkClient] = useState<Point | null>(null);
  const [linkTarget, setLinkTarget] = useState<string | null>(null);
  const [selectedLink, setSelectedLink] = useState<ResearchLink | null>(null);
  const [linkDetailDocked, setLinkDetailDocked] = useState(false);
  const [atlasOpeningBox, setAtlasOpeningBox] = useState<AtlasBox | null>(null);
  const [foundationsOpen, setFoundationsOpen] = useState(false);
  const foundationQuery = useProjectCanvasFoundations(session, active && foundationsOpen && claims.length > 0);

  const cards = useMemo(() => {
    // Titles may change. A stable claim identifier keeps the fallback placement deterministic.
    const ordered = [...claims].sort((a, b) => a.id.localeCompare(b.id));
    const positions = layoutProjectCanvasClaims(ordered, layout.positions);
    return ordered.map((claim) => {
      const node = { id: `goal:${claim.id}`, kind: "goal", title: claim.title ?? undefined, status: claim.status };
      return {
        id: claim.id,
        title: nodeTitle(t, node, { full: true }),
        status: claim.status,
        domain: claim.domain,
        point: positions.get(claim.id)!,
      };
    });
  }, [claims, layout.positions, t]);
  const byId = useMemo(() => new Map(cards.map((card) => [card.id, card])), [cards]);
  const foundationData = foundationsOpen && !foundationQuery.isError ? foundationQuery.data : undefined;
  const foundations = useMemo(() => placeProjectCanvasFoundations(foundationData, byId), [foundationData, byId]);
  const intakeQuery = useProjectCanvasIntake(session, active);
  const intake = intakeQuery.data?.intake;
  const intakeCards = useMemo(() => placeProjectCanvasIntake(intake, cards), [intake, cards]);
  const intakeById = useMemo(() => new Map(intakeCards.map((card) => [card.id, card])), [intakeCards]);
  const placedCards = useMemo(() => [...cards, ...foundations, ...intakeCards], [cards, foundations, intakeCards]);
  const autoIdeaPositions = useMemo(() => {
    if (!ideas.length) return NO_IDEA_POSITIONS;
    const map = new Map<string, Point>();
    const placed: { x: number; y: number; w: number; h: number }[] = placedCards.map((card) => ({
      x: card.point.x,
      y: card.point.y,
      w: WIDTH,
      h: HEIGHT,
    }));
    const collides = (x: number, y: number) =>
      placed.some(
        (box) =>
          x < box.x + box.w + 16 &&
          x + IDEA_WIDTH + 16 > box.x &&
          y < box.y + box.h + 16 &&
          y + IDEA_HEIGHT + 16 > box.y,
      );
    const maxY = placedCards.reduce((acc, card) => Math.max(acc, card.point.y + HEIGHT), 0);
    // Reserve manual placements first, even when a newer idea precedes them in the list.
    for (const idea of ideas) {
      if (idea.x !== null && idea.y !== null) {
        map.set(idea.id, { x: idea.x, y: idea.y });
        placed.push({ x: idea.x, y: idea.y, w: IDEA_WIDTH, h: IDEA_HEIGHT });
      }
    }
    // Let anchored cards take the nearest row so their links do not run behind standalone ideas.
    const pending = ideas.filter((idea) => !map.has(idea.id));
    const anchored = (idea: CanvasIdea) => Boolean(idea.anchor_claim_id && byId.has(idea.anchor_claim_id));
    const columns = Math.max(1, Math.ceil(Math.sqrt(pending.length)));
    let unanchoredIndex = 0;
    for (const idea of pending.sort((a, b) => Number(anchored(b)) - Number(anchored(a)))) {
      const anchor = idea.anchor_claim_id ? byId.get(idea.anchor_claim_id) : undefined;
      let x: number;
      let y = maxY + 48;
      if (anchor) {
        x = anchor.point.x;
        while (collides(x, y)) y += IDEA_HEIGHT + 18;
      } else {
        do {
          x = 24 + (unanchoredIndex % columns) * (IDEA_WIDTH + 24);
          y = maxY + 48 + Math.floor(unanchoredIndex / columns) * (IDEA_HEIGHT + 18);
          unanchoredIndex += 1;
        } while (collides(x, y));
      }
      map.set(idea.id, { x, y });
      placed.push({ x, y, w: IDEA_WIDTH, h: IDEA_HEIGHT });
    }
    return map;
  }, [ideas, placedCards, byId]);

  const cardBounds = useCallback(() => {
    const bounds = placedCards.map((card) => ({
      ...card.point,
      w: WIDTH,
      h: HEIGHT,
      id: "id" in card ? card.id : undefined,
    }));
    // Wrapped titles can make an idea taller than its minimum height. Measure in unscaled map coordinates.
    for (const [id, point] of autoIdeaPositions) {
      const h = ideaNodes.current.get(id)?.offsetHeight || IDEA_HEIGHT;
      bounds.push({ ...point, w: IDEA_WIDTH, h, id: undefined });
    }
    return bounds;
  }, [placedCards, autoIdeaPositions]);

  const visibleLinks = layout.links.filter((link) => byId.has(link.source) && byId.has(link.target));
  const activeSource = linkSource ? byId.get(linkSource) : undefined;
  const activeLink = visibleLinks.find((link) => sameResearchLink(selectedLink, link));
  const drawingLink = linkClient !== null;
  const contextCard = contextTarget && byId.get(contextTarget.id);
  const editingDisabled = Boolean(layoutUnavailable || saving);
  const movingCard = keyboardMove && byId.get(keyboardMove.id);
  const moving = active && movingCard && !editingDisabled && !activeSource ? keyboardMove : null;
  const moveHint = t("projectCanvas.moveHint", {
    confirm: formatShortcut(SHORTCUTS.enter),
    cancel: formatShortcut(SHORTCUTS.escape),
  });
  const center = { x: size.width / 2, y: size.height / 2 };
  const mapBox = atlasPlacement(atlasBox ?? atlasOpeningBox, size.width, size.height, true);

  const dismissContextMenu = useCallback(() => {
    setContextTarget(null);
    onContextClaim(null);
  }, [onContextClaim]);

  const cancelPendingDetails = useCallback(() => {
    if (!pendingDetails.current) return false;
    window.clearTimeout(pendingDetails.current.timer);
    pendingDetails.current = null;
    return true;
  }, []);

  useEffect(
    () => () => {
      cancelPendingDetails();
    },
    [cancelPendingDetails],
  );

  useEffect(() => {
    const pending = pendingDetails.current;
    if (pending && (!active || detailsOpen || pending.id !== selected)) cancelPendingDetails();
  }, [active, cancelPendingDetails, detailsOpen, selected]);

  useEffect(() => {
    if (contextTarget && !contextCard) dismissContextMenu();
  }, [contextCard, contextTarget, dismissContextMenu]);

  useEffect(() => {
    if (keyboardMove && !moving) setKeyboardMove(null);
  }, [keyboardMove, moving]);

  useLayoutEffect(() => {
    if (visibleLinks.length || !removingLastLink.current) return;
    removingLastLink.current = false;
    if (document.activeElement === document.body) stage.current?.focus({ preventScroll: true });
  }, [visibleLinks.length]);

  useEffect(() => {
    const target = stage.current;
    if (!active || !target) return;
    const measure = () => {
      const { width, height } = target.getBoundingClientRect();
      setSize((current) => (current.width === width && current.height === height ? current : { width, height }));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(target);
    return () => observer.disconnect();
  }, [active]);

  const fit = useCallback(
    (all: boolean): Camera | undefined => {
      pendingReveal.current = null;
      const bounds = cardBounds();
      const first = bounds[0];
      if (!first || !viewportWidth || !viewportHeight) return;
      const left = Math.min(...bounds.map(({ x }) => x));
      const top = Math.min(...bounds.map(({ y }) => y));
      const width = Math.max(...bounds.map(({ x, w }) => x + w)) - left;
      const height = Math.max(...bounds.map(({ y, h }) => y + h)) - top;
      const k = Math.min(1.15, Math.max(8, viewportWidth - 40) / width, Math.max(8, viewportHeight - 72) / height);
      if (!all && k < 0.6) {
        // Open at a readable scale on extensive maps; Fit to window can zoom out to the whole layout.
        const scale = 0.6;
        // A row of ideas can exhaust the vertical margin while the entire claim grid still fits.
        const center =
          autoIdeaPositions.size && width * scale <= viewportWidth ? left + width / 2 : first.x + first.w / 2;
        const inset = autoIdeaPositions.size ? Math.min(28, Math.max(0, (viewportHeight - height * scale) / 2)) : 28;
        const next = { x: viewportWidth / 2 - center * scale, y: inset - first.y * scale, k: scale };
        setCamera(next);
        return next;
      }
      const next = {
        x: (viewportWidth - width * k) / 2 - left * k,
        y: (viewportHeight - height * k) / 2 - top * k - 10,
        k,
      };
      setCamera(next);
      return next;
    },
    [autoIdeaPositions, cardBounds, viewportWidth, viewportHeight],
  );

  const lastAutomaticFit = useRef<typeof fit | null>(null);
  useEffect(() => {
    if (!active || movedCamera.current || lastAutomaticFit.current === fit) return;
    lastAutomaticFit.current = fit;
    fit(false);
  }, [active, fit]);

  // Selecting a card keeps the camera still, but the inspector it opens narrows the canvas. Until
  // the researcher pans or zooms, fit again when the canvas changes size, so opening the inspector
  // never pushes cards out of view (#283).
  const cameraAtSelection = useRef<Camera | null>(null);
  const pendingReveal = useRef<{ id: string; camera: Camera } | null>(null);
  const fittedSize = useRef(size);
  useEffect(() => {
    const previous = fittedSize.current;
    fittedSize.current = size;
    if (!active || !previous.width || (previous.width === size.width && previous.height === size.height)) return;
    if (!movedCamera.current || camera !== cameraAtSelection.current) return;
    cameraAtSelection.current = fit(false) ?? null;
  }, [active, camera, fit, size]);

  const fitInArea = useCallback((area: StageArea, bounds: ReturnType<typeof cardBounds>): Camera | undefined => {
    const first = bounds[0];
    if (!first || area.w <= 0 || area.h <= 0) return;
    const left = Math.min(...bounds.map(({ x }) => x));
    const top = Math.min(...bounds.map(({ y }) => y));
    const width = Math.max(...bounds.map(({ x, w }) => x + w)) - left;
    const height = Math.max(...bounds.map(({ y, h }) => y + h)) - top;
    const k = Math.min(1.15, Math.max(8, area.w - 24) / width, Math.max(8, area.h - 48) / height);
    return {
      x: area.x + (area.w - width * k) / 2 - left * k,
      y: area.y + (area.h - height * k) / 2 - top * k,
      k,
    };
  }, []);

  useLayoutEffect(() => {
    // Choose the overview's opening corner once per opening, after the map has
    // been fitted, so that it stays put while the map is panned. A saved
    // position wins (#154). When every corner overlaps cards (for example at
    // 640×460), fit the cards into the free strip beside or above the overview.
    if (!atlasOpen) {
      setAtlasOpeningBox(null);
      return;
    }
    if (atlasBox || atlasOpeningBox || !size.width || !size.height) return;
    if (cards.length && camera === unfittedCamera.current) return;
    const bounds = cardBounds();
    const attempt = atlasOpeningFit(
      size.width,
      size.height,
      bounds.map(({ x, y, w, h, id }) => {
        const rect = worldRectToScreen(camera, { x, y, width: w, height: h });
        return { x: rect.x, y: rect.y, w: rect.w, h: rect.h, selected: id === selected };
      }),
    );
    if (attempt.overlaps && bounds.length && (!movedCamera.current || camera === cameraAtSelection.current)) {
      const reserved = atlasReservedFit(size.width, size.height, bounds);
      const fitted = fitInArea(reserved.area, bounds);
      if (fitted) {
        setCamera(fitted);
        cameraAtSelection.current = fitted;
        movedCamera.current = true;
        setAtlasOpeningBox(reserved.box);
        return;
      }
    }
    setAtlasOpeningBox(attempt.box);
  }, [
    atlasBox,
    atlasOpen,
    atlasOpeningBox,
    camera,
    cards.length,
    cardBounds,
    fitInArea,
    selected,
    size.height,
    size.width,
  ]);

  useEffect(() => {
    if (!active) return;
    const id = detailsOpen ? selected : null;
    if (!id) {
      inspected.current = null;
      return;
    }
    const point = byId.get(id)?.point;
    const { width, height } = size;
    if (!point || width <= 0 || height <= 0) return;
    const previous = inspected.current;
    if (previous?.id === id && previous.width === width && previous.height === height) return;
    inspected.current = { id, width, height };
    if (previous?.id !== id && contextTarget?.id === id) return;
    const isReveal = pendingReveal.current?.id === id;
    const neighbours = cards
      .filter((card) => card.id !== id)
      .map(({ point: neighbour }) => ({
        point: neighbour,
        distance: Math.hypot(neighbour.x - point.x, neighbour.y - point.y),
      }))
      .sort((a, b) => a.distance - b.distance);
    // Preserve both sides when the second nearest card has an equally close neighbour.
    const neighbourhood = neighbours.filter(({ distance }, index) => index < 2 || distance === neighbours[1]?.distance);
    setCamera((current) => {
      const revealActive = isReveal && pendingReveal.current?.camera === current;
      const fitWidth = Math.max(1, width - 16);
      const fitHeight = Math.max(1, height - 16);
      const maxCardFit = Math.min(1, fitWidth / WIDTH, fitHeight / HEIGHT);
      const readableFloor = Math.min(MIN_REVEAL_SCALE, maxCardFit);
      const neighbourFloor = Math.min(MIN_NEIGHBOUR_SCALE, maxCardFit);
      const baseK = revealActive ? Math.max(current.k, readableFloor) : current.k;
      let k = Math.min(baseK, fitWidth / WIDTH, fitHeight / HEIGHT);
      let left = point.x;
      let right = point.x + WIDTH;
      let top = point.y;
      let bottom = point.y + HEIGHT;
      for (const { point: other } of neighbourhood) {
        const nextLeft = Math.min(left, other.x);
        const nextRight = Math.max(right, other.x + WIDTH);
        const nextTop = Math.min(top, other.y);
        const nextBottom = Math.max(bottom, other.y + HEIGHT);
        const fit = Math.min(k, fitWidth / (nextRight - nextLeft), fitHeight / (nextBottom - nextTop));
        if (revealActive && fit < neighbourFloor) break;
        k = fit;
        [left, right, top, bottom] = [nextLeft, nextRight, nextTop, nextBottom];
      }
      const anchorX = point.x + WIDTH / 2;
      const anchorY = point.y + HEIGHT / 2;
      const startX = revealActive ? width / 2 - anchorX * k : current.x + anchorX * (current.k - k);
      const startY = revealActive ? height / 2 - anchorY * k : current.y + anchorY * (current.k - k);
      const x = visibleOffset(startX, left * k, (right - left) * k, width);
      const y = visibleOffset(startY, top * k, (bottom - top) * k, height);
      const next = x === current.x && y === current.y && k === current.k ? current : { x, y, k };
      if (revealActive) pendingReveal.current = { id, camera: next };
      return next;
    });
  }, [active, byId, cards, detailsOpen, selected, size, contextTarget?.id]);

  useCanvasWheel(stage, {
    captureVerticalPan: true,
    shouldIgnore: (event) => Boolean((event.target as Element).closest(".atlas")) || Boolean(gesture.current),
    onZoom: (factor, at) => {
      pendingReveal.current = null;
      movedCamera.current = true;
      setCamera((current) => zoomCamera(current, factor, at));
    },
    onPan: (dx, dy) => {
      pendingReveal.current = null;
      movedCamera.current = true;
      setCamera((current) => panCamera(current, dx, dy));
    },
  });

  function zoom(factor: number) {
    pendingReveal.current = null;
    movedCamera.current = true;
    setCamera((current) => {
      const selectedCard = selected ? byId.get(selected) : undefined;
      if (selectedCard && size.width > 0 && size.height > 0) {
        const sx = current.x + (selectedCard.point.x + WIDTH / 2) * current.k;
        const sy = current.y + (selectedCard.point.y + HEIGHT / 2) * current.k;
        const visible =
          sx + (WIDTH * current.k) / 2 >= 0 &&
          sx - (WIDTH * current.k) / 2 <= size.width &&
          sy + (HEIGHT * current.k) / 2 >= 0 &&
          sy - (HEIGHT * current.k) / 2 <= size.height;
        if (visible) {
          const zoomed = zoomCamera(current, factor, { x: sx, y: sy });
          const x = visibleOffset(zoomed.x, selectedCard.point.x * zoomed.k, WIDTH * zoomed.k, size.width);
          const y = visibleOffset(zoomed.y, selectedCard.point.y * zoomed.k, HEIGHT * zoomed.k, size.height);
          return { ...zoomed, x, y };
        }
      }
      return zoomCamera(current, factor, center);
    });
  }

  function openContextMenu(id: string, anchor: ContextMenuAnchor) {
    cancelPendingDetails();
    setKeyboardMove(null);
    movedCamera.current = true;
    setContextTarget({ id, anchor });
    onContextClaim(id);
  }

  function beginMove(id: string) {
    const origin = byId.get(id)?.point;
    if (!origin || editingDisabled || activeSource) return;
    cancelPendingDetails();
    setKeyboardMove({ id, origin, point: origin });
    nodes.current.get(id)?.focus({ preventScroll: true });
  }

  function moveAction(id: string): FloatingOption {
    const origin = byId.get(id)?.point;
    return graphAction(t, "move-card", origin && !editingDisabled && !activeSource ? () => beginMove(id) : undefined);
  }

  function cardUnderPointer(point: Point) {
    const card = document.elementFromPoint(point.x, point.y)?.closest<HTMLButtonElement>(".project-canvas-node");
    return card && stage.current?.contains(card) ? (card.dataset.claimId ?? null) : null;
  }

  useLayoutEffect(() => {
    if (linkClient) setLinkTarget(cardUnderPointer(linkClient));
  }, [linkClient, camera]);

  useEffect(() => {
    if (!drawingLink) return;
    let frame: number;
    let previous = performance.now();
    const pan = (now: number) => {
      const current = linkGesture.current;
      const rect = stage.current?.getBoundingClientRect();
      if (!current || !rect) return;
      const x = current.client.x - rect.left;
      const y = current.client.y - rect.top;
      const width = Math.min(rect.width, size.width);
      const time = Math.min(32, now - previous);
      previous = now;
      if (x >= 0 && x <= width && y >= 0 && y <= rect.height) {
        const dx = edgeScroll(x, width) * time * 0.5;
        const dy = edgeScroll(y, rect.height) * time * 0.5;
        if (dx || dy) setCamera((view) => ({ ...view, x: view.x + dx, y: view.y + dy }));
      }
      frame = requestAnimationFrame(pan);
    };
    frame = requestAnimationFrame(pan);
    return () => cancelAnimationFrame(frame);
  }, [drawingLink, size.width]);

  function beginLink(id: string) {
    cancelPendingDetails();
    setKeyboardMove(null);
    proofClick.current = null;
    setSelectedLink(null);
    setLinkNotice("");
    setLinkSource(id);
  }

  function endLink() {
    const current = linkGesture.current;
    linkGesture.current = null;
    setLinkClient(null);
    setLinkTarget(null);
    setLinkSource(null);
    if (current?.handle.hasPointerCapture(current.pointer)) current.handle.releasePointerCapture(current.pointer);
  }

  function alreadyLinked(source: string, target: string) {
    return visibleLinks.some((link) => sameResearchLink(link, { source, target }));
  }

  function createLink(source: string, target: string) {
    endLink();
    if (editingDisabled || !byId.has(source) || !byId.has(target)) return false;
    if (source === target) {
      setLinkNotice(t("projectCanvas.linkToAnother"));
      return false;
    }
    if (alreadyLinked(source, target)) {
      setLinkNotice(t("projectCanvas.linkAlreadyExists"));
      return false;
    }
    setLinkNotice("");
    onLayout({ action: "link", source, target, directed: true });
    return true;
  }

  function removeLink(link: ResearchLink) {
    if (editingDisabled) return;
    setSelectedLink(null);
    removingLastLink.current = visibleLinks.length === 1;
    onLayout({ action: "unlink", source: link.source, target: link.target, directed: isDirectedResearchLink(link) });
  }

  function flipLink(link: ResearchLink) {
    if (editingDisabled) return;
    const flipped: ResearchLink = {
      source: link.target,
      target: link.source,
      directed: true,
      ...(link.relation ? { relation: link.relation } : {}),
    };
    setSelectedLink(flipped);
    setLinkNotice("");
    onLayout({ action: "link", ...flipped });
  }

  function updateLinkRelation(link: ResearchLink, relation: LinkRelation) {
    if (editingDisabled) return;
    const updated: ResearchLink = {
      source: link.source,
      target: link.target,
      directed: isDirectedResearchLink(link),
      relation,
    };
    setSelectedLink(updated);
    setLinkNotice("");
    onLayout({ action: "link", ...updated });
  }

  function resetLayout() {
    if (editingDisabled || Object.keys(layout.positions).length === 0) return;
    setLinkNotice(t("projectCanvas.layoutReset"));
    onLayout({ action: "reset-layout" });
  }

  function startLinkDrag(event: PointerEvent<HTMLButtonElement>, source: string) {
    if (event.button !== 0 || event.ctrlKey || editingDisabled || gesture.current || linkGesture.current) return;
    event.preventDefault();
    event.stopPropagation();
    const handle = event.currentTarget;
    const client = { x: event.clientX, y: event.clientY };
    handle.setPointerCapture(event.pointerId);
    linkGesture.current = { pointer: event.pointerId, handle, source, client };
    beginLink(source);
    setLinkClient(client);
    movedCamera.current = true;
    handle.focus({ preventScroll: true });
  }

  function linkAction(id: string | null): FloatingOption {
    const disabled = !activeSource && (!id || cards.length < 2 || editingDisabled);
    return graphAction(
      t,
      activeSource ? "cancel-link" : "link-claim",
      disabled
        ? undefined
        : () => {
            if (activeSource) endLink();
            else if (id) beginLink(id);
          },
      disabled ? t("graphActions.linkUnavailable") : undefined,
    );
  }

  function choose(id: string, openDetails = true) {
    pendingReveal.current = null;
    if (activeSource) {
      if (!createLink(activeSource.id, id)) return;
    } else {
      setLinkNotice("");
      setSelectedLink(null);
    }
    if (!movedCamera.current || camera === cameraAtSelection.current) cameraAtSelection.current = camera;
    movedCamera.current = true;
    onSelect(id, openDetails);
  }

  function clickCard(event: MouseEvent<HTMLButtonElement>, id: string) {
    const chooseCard = !event.ctrlKey && (event.detail === 0 || draggedCard.current !== id);
    const plain = chooseCard && !activeSource && !event.metaKey && !event.altKey && !event.shiftKey;
    const open = plain && event.detail === 2 && proofClick.current === id && onOpenProof;
    proofClick.current = plain && event.detail === 1 ? id : null;
    draggedCard.current = null;
    cancelPendingDetails();
    if (open) {
      open(id);
      return;
    }
    if (!chooseCard) return;

    // The compact inspector overlays the map and moves cards into the remaining space.
    // Highlight immediately and keep the pointer target in place for a second click.
    if (
      plain &&
      event.detail === 1 &&
      onOpenProof &&
      !detailsOpen &&
      getComputedStyle(event.currentTarget).getPropertyValue("--map-inspector-overlay").trim() === "1"
    ) {
      choose(id, false);
      pendingDetails.current = {
        id,
        timer: window.setTimeout(() => {
          pendingDetails.current = null;
          onDetailsChange(true);
        }, DOUBLE_CLICK_MS),
      };
    } else {
      choose(id);
    }
  }

  function reveal(id: string) {
    const card = byId.get(id);
    if (!card) return;
    cancelPendingDetails();
    // Finding a card is navigation. Only a deliberate card activation completes a link.
    movedCamera.current = true;
    setLinkNotice("");
    const next = revealCamera(card.point, camera.k, size.width, size.height);
    pendingReveal.current = { id, camera: next };
    onSelect(id);
    setCamera(next);
    nodes.current.get(id)?.focus({ preventScroll: true });
  }

  function startGesture(event: PointerEvent<HTMLElement>, id?: string, kind: "claim" | "idea" = "claim") {
    if (event.button !== 0 || event.ctrlKey || gesture.current || linkGesture.current || moving) return;
    if (pendingDetails.current?.id !== id) cancelPendingDetails();
    draggedCard.current = null;
    const origin = id ? (kind === "idea" ? ideaPosition(id) : byId.get(id)?.point) : camera;
    if (!origin || (id && (activeSource || (kind === "claim" && editingDisabled)))) return;
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    gesture.current = {
      pointer: event.pointerId,
      start: { x: event.clientX, y: event.clientY },
      origin,
      moved: false,
      id,
      kind: id ? kind : undefined,
    };
  }

  function draggedPoint(current: Gesture, x: number, y: number): Point {
    const next = dragWorldPoint(current.origin, current.start, { x, y }, camera);
    return { x: coordinate(next.x), y: coordinate(next.y) };
  }

  function moveGesture(event: PointerEvent<HTMLDivElement>) {
    const linking = linkGesture.current;
    if (linking?.pointer === event.pointerId) {
      linking.client = { x: event.clientX, y: event.clientY };
      setLinkClient(linking.client);
      return;
    }
    const current = gesture.current;
    if (!current || current.pointer !== event.pointerId) return;
    const dx = event.clientX - current.start.x;
    const dy = event.clientY - current.start.y;
    if (!current.moved && Math.hypot(dx, dy) < 4) return;
    if (!current.moved) cancelPendingDetails();
    current.moved = true;
    movedCamera.current = true;
    if (current.id) {
      setPreview({
        id: current.id,
        kind: current.kind,
        point: draggedPoint(current, event.clientX, event.clientY),
      });
    } else {
      pendingReveal.current = null;
      setPanning(true);
      setCamera((value) => ({ ...value, x: current.origin.x + dx, y: current.origin.y + dy }));
    }
  }

  function finishGesture(event: PointerEvent<HTMLDivElement>, save: boolean) {
    const linking = linkGesture.current;
    if (linking?.pointer === event.pointerId) {
      const target = save && cardUnderPointer({ x: event.clientX, y: event.clientY });
      if (target) createLink(linking.source, target);
      else endLink();
      return;
    }
    const current = gesture.current;
    if (!current || current.pointer !== event.pointerId) return;
    gesture.current = null;
    if (save && current.id && current.moved) {
      draggedCard.current = current.id;
      const point = draggedPoint(current, event.clientX, event.clientY);
      if (point.x !== current.origin.x || point.y !== current.origin.y) {
        if (current.kind === "idea") onMoveIdea?.(current.id, point.x, point.y);
        else if (!editingDisabled) onLayout({ action: "move", id: current.id, ...point });
      }
    }
    setPreview(null);
    setPanning(false);
  }

  function moveByKey(event: KeyboardEvent<HTMLButtonElement>, move: KeyboardMove) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.nativeEvent.isComposing) return;
    const { id, origin, point } = move;
    if (event.key === SHORTCUTS.enter || event.key === SHORTCUTS.escape) {
      event.preventDefault();
      setKeyboardMove(null);
      if (event.key === SHORTCUTS.enter && !event.repeat && (point.x !== origin.x || point.y !== origin.y))
        onLayout({ action: "move", id, ...point });
      return;
    }
    const delta = directions[event.key];
    if (!delta) return;
    event.preventDefault();
    const step = event.shiftKey ? 32 : 8;
    movedCamera.current = true;
    setKeyboardMove((current) => {
      if (!current || current.id !== id) return current;
      return {
        ...current,
        point: {
          x: coordinate(current.point.x + delta[0] * step),
          y: coordinate(current.point.y + delta[1] * step),
        },
      };
    });
  }

  const canToggleDetails = Boolean(selected || detailsOpen);
  function toggleDetails() {
    cancelPendingDetails();
    movedCamera.current = true;
    onDetailsChange(!detailsOpen);
  }

  function onCanvasKey(event: KeyboardEvent<HTMLDivElement>) {
    if (
      event.defaultPrevented ||
      !(event.target instanceof Element) ||
      !event.currentTarget.contains(event.target) ||
      event.nativeEvent.isComposing ||
      event.target.closest("input, select, textarea, [contenteditable]")
    )
      return;
    if (event.key === "Escape") {
      if (cancelPendingDetails()) {
        proofClick.current = null;
        event.preventDefault();
      }
      if (activeSource) {
        endLink();
        event.preventDefault();
      } else if (activeLink) {
        setSelectedLink(null);
        stage.current?.focus({ preventScroll: true });
        event.preventDefault();
      }
      return;
    }
    if (
      activeLink &&
      !event.altKey &&
      !event.ctrlKey &&
      !event.metaKey &&
      (event.key === "Delete" || event.key === "Backspace")
    ) {
      event.preventDefault();
      removeLink(activeLink);
      stage.current?.focus({ preventScroll: true });
      return;
    }
    if (activeSource && !drawingLink && !event.altKey && !event.ctrlKey && !event.metaKey) {
      const delta = directions[event.key];
      if (delta || event.key === "Tab") {
        const targets = cards.filter((card) => card.id !== activeSource.id);
        if (!targets.length) return;
        event.preventDefault();
        const currentId = (document.activeElement as HTMLElement | null)?.dataset.claimId;
        const next = delta ? delta[0] + delta[1] : event.shiftKey ? -1 : 1;
        const index = targets.findIndex((card) => card.id === currentId);
        const card =
          targets[index < 0 ? (next < 0 ? targets.length - 1 : 0) : (index + next + targets.length) % targets.length];
        if (!card) return;
        const point = position(card.id);
        movedCamera.current = true;
        setCamera((view) => ({
          ...view,
          x: visibleOffset(view.x, point.x * view.k, WIDTH * view.k, size.width),
          y: visibleOffset(view.y, point.y * view.k, HEIGHT * view.k, size.height),
        }));
        nodes.current.get(card.id)?.focus({ preventScroll: true });
        return;
      }
    }
    if (
      !event.repeat &&
      !event.altKey &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.shiftKey &&
      event.target instanceof HTMLElement
    ) {
      const key = event.key.toUpperCase();
      if (key === SHORTCUTS.details && canToggleDetails) {
        event.preventDefault();
        toggleDetails();
        return;
      }
      if (key === SHORTCUTS.atlas) {
        event.preventDefault();
        onToggleAtlas();
        return;
      }
    }
    if (event.target !== stage.current) return;
    const delta = directions[event.key];
    if (delta) {
      movedCamera.current = true;
      setCamera((current) => ({ ...current, x: current.x - delta[0] * 48, y: current.y - delta[1] * 48 }));
    } else if (event.key === "+" || event.key === "=") zoom(1.2);
    else if (event.key === "-") zoom(1 / 1.2);
    else if (event.key === SHORTCUTS.fit) fit(true);
    else return;
    event.preventDefault();
  }

  function position(id: string) {
    return moving?.id === id
      ? moving.point
      : preview?.id === id && preview.kind !== "idea"
        ? preview.point
        : byId.get(id)!.point;
  }

  function ideaPosition(id: string): Point | undefined {
    if (preview?.kind === "idea" && preview.id === id) return preview.point;
    return autoIdeaPositions.get(id);
  }

  const formalEdges = useMemo(() => {
    const edges: { source: string; target: string }[] = [];
    for (const claim of claims) {
      if (!byId.has(claim.id)) continue;
      for (const prereq of claim.uses ?? []) {
        if (prereq !== claim.id && byId.has(prereq)) edges.push({ source: prereq, target: claim.id });
      }
    }
    return edges;
  }, [claims, byId]);

  const toolbarLink = linkAction(selected);
  const midpoint = activeLink && connect(position(activeLink.source), position(activeLink.target)).midpoint;
  const detailPosition =
    midpoint && !linkDetailDocked && !atlasOpen
      ? placeLinkDetail(
          midpoint,
          size,
          [...cards.map((card) => position(card.id)), ...foundations.map(({ point }) => point)],
          camera,
        )
      : null;
  useLayoutEffect(() => {
    // Keep the fallback outside the stage until another link is selected. Adding
    // the fallback row can itself resize the stage.
    if (activeLink && !detailPosition && size.height > 0 && !linkDetailDocked) setLinkDetailDocked(true);
  }, [activeLink, detailPosition, size.height, linkDetailDocked]);

  const sourceName = activeLink ? byId.get(activeLink.source)!.title : "";
  const targetName = activeLink ? byId.get(activeLink.target)!.title : "";
  const activeLinkDirected = activeLink ? isDirectedResearchLink(activeLink) : false;
  const linkLabel = t(activeLinkDirected ? "projectCanvas.directedLinkDescription" : "projectCanvas.linkDescription", {
    source: sourceName,
    target: targetName,
  });
  const linkDetails = activeLink && (
    <div
      className="project-canvas-link-detail"
      data-in-canvas={detailPosition ? "true" : undefined}
      style={detailPosition ?? undefined}
      role="group"
      aria-label={linkLabel}
    >
      <div className="project-canvas-link-names" title={linkLabel} aria-hidden="true">
        <span>{sourceName}</span>
        <span>{activeLinkDirected ? "→" : "↔"}</span>
        <span>{targetName}</span>
      </div>
      {/* trellin-native: Compact inline link-relation picker on the canvas without opening a second floating layer. */}
      <select
        className="project-canvas-link-relation"
        aria-label={t("projectCanvas.linkRelation")}
        value={activeLink.relation ?? "related"}
        disabled={editingDisabled}
        onChange={({ target }) => {
          updateLinkRelation(activeLink, target.value as LinkRelation);
        }}
      >
        {LINK_RELATIONS.map((kind) => (
          <option key={kind} value={kind}>
            {t(`projectCanvas.linkRelations.${kind}`)}
          </option>
        ))}
      </select>
      <Button
        unstyled
        type="button"
        className="button"
        disabled={editingDisabled}
        onClick={() => {
          flipLink(activeLink);
        }}
      >
        {t("projectCanvas.flipDirection")}
      </Button>
      <Button
        unstyled
        type="button"
        className="button"
        disabled={editingDisabled}
        onClick={() => {
          removeLink(activeLink);
          stage.current?.focus({ preventScroll: true });
        }}
      >
        {t("projectCanvas.remove")}
      </Button>
    </div>
  );
  const validTarget =
    activeSource && linkTarget && activeSource.id !== linkTarget && !alreadyLinked(activeSource.id, linkTarget)
      ? linkTarget
      : null;
  const canvasBounds = linkClient && stage.current?.getBoundingClientRect();
  const linkEnd =
    linkClient && canvasBounds
      ? screenToWorld(camera, { x: linkClient.x - canvasBounds.left, y: linkClient.y - canvasBounds.top })
      : null;

  const snappedLink: ResearchLink | null =
    activeSource && validTarget ? { source: activeSource.id, target: validTarget, directed: true } : null;
  const snappedConnection = snappedLink && connect(position(snappedLink.source), position(snappedLink.target));
  const previewPath = snappedConnection
    ? snappedConnection.path
    : activeSource &&
      linkEnd &&
      linkPreview({ x: activeSource.point.x + WIDTH / 2, y: activeSource.point.y + HEIGHT }, linkEnd);
  const foundationsLabel = t("projectCanvas.foundations.label");
  const foundationNotice =
    foundationsOpen && claims.length > 0 && !foundations.length
      ? t(
          foundationQuery.isError
            ? "projectCanvas.foundations.unavailable"
            : foundationQuery.isPending
              ? "common.loading"
              : "projectCanvas.foundations.empty",
        )
      : null;

  return (
    <div className="project-canvas" onKeyDown={onCanvasKey}>
      <div className="project-canvas-tools">
        <IconHint label={toolbarLink.label} shortcut={toolbarLink.shortcut}>
          <Button
            unstyled
            type="button"
            className="button map-view-toggle"
            aria-label={toolbarLink.label}
            disabled={toolbarLink.disabled}
            onClick={(event) => {
              event.currentTarget.focus();
              toolbarLink.onSelect?.();
            }}
          >
            {toolbarLink.icon}
          </Button>
        </IconHint>
        <IconHint label={t("projectCanvas.findClaim")}>
          <Picker
            label={t("projectCanvas.findClaim")}
            searchLabel={t("projectCanvas.searchClaims")}
            emptyLabel={t("projectCanvas.noMatches")}
            trigger={<WorkbenchIcon name="search" />}
            triggerClassName="button map-view-toggle project-canvas-find"
            className="project-canvas-popover"
            groups={[
              { options: cards.map(({ id, title, domain }) => ({ id, label: title, ...domainOption(t, domain) })) },
            ]}
            value={selected ?? undefined}
            focusOnSelect={false}
            onSelect={reveal}
          />
        </IconHint>
        {visibleLinks.length > 0 && (
          <Menu
            label={t("projectCanvas.researchLinks")}
            trigger={
              <>
                {t("projectCanvas.researchLinks")}
                <Chevron />
              </>
            }
            triggerClassName="project-canvas-menu-trigger"
            className="project-canvas-popover"
            groups={[
              {
                options: visibleLinks.map((link) => {
                  const { source, target } = link;
                  const directed = isDirectedResearchLink(link);
                  return {
                    id: `${source}:${target}`,
                    label: t(directed ? "projectCanvas.removeDirectedLink" : "projectCanvas.removeLink", {
                      source: byId.get(source)!.title,
                      target: byId.get(target)!.title,
                    }),
                    disabled: editingDisabled,
                    destructive: true,
                    onSelect: () => removeLink(link),
                  };
                }),
              },
            ]}
          />
        )}
        {Object.keys(layout.positions).length > 0 && (
          <Button
            unstyled
            type="button"
            className="button"
            disabled={editingDisabled}
            onClick={() => {
              resetLayout();
              stage.current?.focus({ preventScroll: true });
            }}
          >
            {t("projectCanvas.resetLayout")}
          </Button>
        )}
        <Button
          unstyled
          ref={resultsToggle}
          type="button"
          className="button"
          aria-expanded={resultsOpen}
          aria-controls={resultsId}
          disabled={Boolean(activeSource)}
          onClick={() => setResultsOpen((open) => !open)}
        >
          {t("spaces.entries.results")}
        </Button>
        {dispatchRuns.length > 0 && (
          <Button
            ref={dispatchToggle}
            unstyled
            className="button"
            aria-expanded={dispatchOpen}
            aria-controls={dispatchId}
            disabled={Boolean(activeSource)}
            onClick={() => setDispatchOpen((open) => !open)}
          >
            {t("projectCanvas.dispatch.toggle", { count: dispatchRuns.length })}
          </Button>
        )}
        <div className="map-view-toggles">
          <IconHint label={foundationsLabel}>
            <Button
              unstyled
              type="button"
              className="button map-view-toggle"
              aria-pressed={foundationsOpen}
              aria-label={foundationsLabel}
              disabled={!cards.length || Boolean(activeSource)}
              onClick={() => setFoundationsOpen((open) => !open)}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <rect x="3.5" y="4" width="7" height="5" rx="1.5" />
                <rect x="13.5" y="4" width="7" height="5" rx="1.5" />
                <path d="M7 9v3l5 3 5-3V9m-5 6v5m-3-3 3 3 3-3" />
              </svg>
            </Button>
          </IconHint>
          <MapViewToggle
            label={t("canvasShell.details")}
            shortcut={SHORTCUTS.details}
            pressed={detailsOpen}
            onToggle={toggleDetails}
            disabled={!canToggleDetails}
            details
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" />
              <path d="M14.5 4.5v15" />
            </svg>
          </MapViewToggle>
          <MapViewToggle
            label={t("sidebar.atlas")}
            shortcut={SHORTCUTS.atlas}
            pressed={atlasOpen}
            onToggle={onToggleAtlas}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="12" cy="12" r="8" />
              <ellipse cx="12" cy="12" rx="3.6" ry="8" />
              <path d="M4 12h16" />
            </svg>
          </MapViewToggle>
        </div>
      </div>
      {!detailPosition && linkDetails}
      <section
        id={resultsId}
        className="canvas-work-results"
        hidden={!resultsOpen}
        aria-label={t("spaces.entries.results")}
        onKeyDown={(event) => {
          event.stopPropagation();
          if (event.key === "Escape") {
            event.preventDefault();
            setResultsOpen(false);
            resultsToggle.current?.focus();
          }
        }}
      >
        {resultsOpen && active && (
          <CanvasWorkResults
            key={JSON.stringify([session, workspace])}
            session={session}
            workspace={workspace}
            claimTitle={(id) => byId.get(id)?.title}
            onLocate={(id) => {
              setResultsOpen(false);
              reveal(id);
            }}
          />
        )}
      </section>
      {dispatchRuns.length > 0 && (
        <section
          id={dispatchId}
          className="canvas-dispatch-panel"
          hidden={!dispatchOpen}
          aria-label={t("projectCanvas.dispatch.title")}
          onKeyDown={(event) => {
            event.stopPropagation();
            if (event.key === "Escape") {
              event.preventDefault();
              setDispatchOpen(false);
              dispatchToggle.current?.focus();
            }
          }}
        >
          {dispatchOpen && active && (
            <ProjectCanvasDispatch
              runs={dispatchRuns}
              claimTitle={(id) => byId.get(id)?.title}
              onLocate={(id) => {
                setDispatchOpen(false);
                reveal(id);
              }}
              onClose={() => {
                setDispatchOpen(false);
                dispatchToggle.current?.focus();
              }}
            />
          )}
        </section>
      )}
      <div
        ref={stage}
        className="stage project-canvas-stage"
        tabIndex={0}
        role="application"
        aria-label={t("projectCanvas.label")}
        data-panning={panning ? "true" : undefined}
        data-linking={activeSource ? "true" : undefined}
        onPointerDown={(event) => {
          if (
            event.currentTarget.contains(event.target as Node) &&
            !(event.target as Element).closest(
              "button, .atlas, .project-canvas-link, .project-canvas-link-detail, .project-canvas-foundation",
            )
          ) {
            setSelectedLink(null);
            startGesture(event);
          }
        }}
        onPointerMove={moveGesture}
        onPointerUp={(event) => finishGesture(event, true)}
        onPointerCancel={(event) => finishGesture(event, false)}
        onLostPointerCapture={(event) => finishGesture(event, false)}
      >
        {(moving || activeSource || linkNotice) && (
          <p className="project-canvas-message" role="status">
            {moving
              ? moveHint
              : activeSource
                ? t("projectCanvas.chooseLinkTarget", { title: activeSource.title })
                : linkNotice}
          </p>
        )}
        <div
          className="plot project-canvas-plot"
          style={
            {
              transform: cameraTransform(camera),
              "--map-inverse-scale": inverseScale(camera),
            } as React.CSSProperties
          }
        >
          <svg
            className="project-canvas-paths"
            width="1"
            height="1"
            aria-label={t("projectCanvas.researchLinks")}
            style={
              {
                "--link-arrow": `url(#${arrowId}-edge)`,
                "--link-arrow-active": `url(#${arrowId}-accent)`,
              } as React.CSSProperties
            }
          >
            <defs>
              <marker
                id={`${arrowId}-edge`}
                viewBox="0 0 10 10"
                refX="8.5"
                refY="5"
                markerWidth="8"
                markerHeight="8"
                orient="auto"
                markerUnits="userSpaceOnUse"
              >
                <path className="project-canvas-arrow-edge" d="M 1 1.5 L 8.5 5 L 1 8.5 z" />
              </marker>
              <marker
                id={`${arrowId}-accent`}
                viewBox="0 0 10 10"
                refX="8.5"
                refY="5"
                markerWidth="8"
                markerHeight="8"
                orient="auto"
                markerUnits="userSpaceOnUse"
              >
                <path className="project-canvas-arrow-accent" d="M 1 1.5 L 8.5 5 L 1 8.5 z" />
              </marker>
            </defs>
            {foundations.flatMap(({ node, point, targets }) =>
              targets.map((target) => {
                const fromX = point.x + WIDTH / 2;
                const fromY = point.y + HEIGHT;
                const at = position(target);
                const toX = at.x + WIDTH / 2;
                const middle = (fromY + at.y) / 2;
                return (
                  <path
                    key={`${node.id}:${target}`}
                    data-basis-edge=""
                    data-source={node.id}
                    data-target={target}
                    d={`M ${fromX} ${fromY} C ${fromX} ${middle}, ${toX} ${middle}, ${toX} ${at.y}`}
                    aria-hidden="true"
                  />
                );
              }),
            )}
            {intake?.links.map(({ prerequisite, dependent }) => {
              const before = intakeById.get(prerequisite);
              const after = intakeById.get(dependent);
              if (!before || !after) return null;
              return (
                <path
                  className="project-canvas-intake-link"
                  key={`${prerequisite}:${dependent}`}
                  d={connect(before.point, after.point).path}
                  role="img"
                  aria-label={t("projectCanvas.intake.suggestedLink", {
                    prerequisite: before.node.label,
                    dependent: after.node.label,
                  })}
                />
              );
            })}
            {formalEdges.map(({ source, target }) => (
              <path
                key={`formal:${source}:${target}`}
                data-formal-dependency="true"
                data-source={source}
                data-target={target}
                d={connect(position(source), position(target)).path}
                aria-hidden="true"
              />
            ))}
            {ideas.flatMap((idea) => {
              const ideaPoint = ideaPosition(idea.id);
              if (!ideaPoint) return [];
              const endpoints = [
                ...(idea.anchor_claim_id && byId.has(idea.anchor_claim_id)
                  ? [{ claimId: idea.anchor_claim_id, relation: idea.relation }]
                  : []),
                ...idea.related_claim_ids
                  .filter((cid) => cid !== idea.anchor_claim_id && byId.has(cid))
                  .map((claimId) => ({ claimId, relation: "potential_link" as const })),
              ];
              return endpoints.map(({ claimId, relation }) => (
                <path
                  key={`idea:${idea.id}:${claimId}`}
                  data-idea-link="true"
                  data-idea-relation={relation}
                  d={connectBoxes(position(claimId), WIDTH, HEIGHT, ideaPoint, IDEA_WIDTH, IDEA_HEIGHT).path}
                  aria-hidden="true"
                />
              ));
            })}
            {visibleLinks.map((link) => {
              const { source, target } = link;
              const directed = isDirectedResearchLink(link);
              const path = connect(position(source), position(target)).path;
              const select = () => {
                if (activeSource) return;
                cancelPendingDetails();
                movedCamera.current = true;
                setLinkDetailDocked(false);
                setSelectedLink(link);
              };
              return (
                <g
                  className="project-canvas-link"
                  key={`${source}:${target}`}
                  tabIndex={0}
                  role="button"
                  aria-label={t(directed ? "projectCanvas.selectDirectedLink" : "projectCanvas.selectLink", {
                    source: byId.get(source)!.title,
                    target: byId.get(target)!.title,
                  })}
                  aria-pressed={sameResearchLink(selectedLink, link)}
                  onClick={(event) => {
                    event.currentTarget.focus({ preventScroll: true });
                    select();
                  }}
                  onKeyDown={(event) => {
                    if (event.key !== "Enter" && event.key !== " ") return;
                    event.preventDefault();
                    select();
                  }}
                >
                  <path
                    data-research-link=""
                    data-directed={directed ? "true" : undefined}
                    data-relation={link.relation}
                    d={path}
                    aria-hidden="true"
                  />
                  <path className="project-canvas-link-hit" d={path} aria-hidden="true" />
                </g>
              );
            })}
            {previewPath && <path className="project-canvas-link-preview" d={previewPath} aria-hidden="true" />}
          </svg>
          {foundations.map(({ node, point, targets }) => (
            <ProjectCanvasFoundationCard
              key={node.id}
              node={node}
              point={point}
              targets={targets.map((target) => byId.get(target)!.title)}
              disabled={Boolean(activeSource)}
              onFocus={() => {
                movedCamera.current = true;
                setCamera((view) => ({
                  ...view,
                  x: visibleOffset(view.x, point.x * view.k, WIDTH * view.k, size.width),
                  y: visibleOffset(view.y, point.y * view.k, HEIGHT * view.k, size.height),
                }));
              }}
            />
          ))}
          {intakeCards.map(({ node, point }) => (
            <ProjectCanvasIntakeCard
              key={node.id}
              node={node}
              point={point}
              prerequisites={(intake?.links ?? [])
                .filter((edge) => edge.dependent === node.id)
                .flatMap((edge) => intakeById.get(edge.prerequisite)?.node ?? [])}
              disabled={Boolean(activeSource)}
              onKeyboardFocus={() => {
                movedCamera.current = true;
                setCamera((view) => ({
                  ...view,
                  x: visibleOffset(view.x, point.x * view.k, WIDTH * view.k, size.width),
                  y: visibleOffset(view.y, point.y * view.k, HEIGHT * view.k, size.height),
                }));
              }}
            />
          ))}
          {cards.map((card) => {
            const at = position(card.id);
            const menu = contextMenuProps((anchor) => openContextMenu(card.id, anchor));
            const keyboardMoving = moving?.id === card.id;
            const movingShortcuts = keyboardMoving
              ? ` ${[...SHORTCUTS.arrows, SHORTCUTS.enter, SHORTCUTS.escape].join(" ")}`
              : "";
            const progress = claimProgressText(t, claimProgress?.get(card.id), card.status);
            const activeAgents = claimProgress?.get(card.id)?.activeAgents;
            const activeAgent = activeAgents?.[0];
            const activeAgentLabel = activeAgent
              ? t("projectCanvas.activeAgent", {
                  agent: activeAgent.agentName,
                  stage: t(`squadRun.stages.${activeAgent.stage}`),
                })
              : undefined;
            const pinned = pinCounts?.get(card.id);
            const pinLabel = pinned ? t("proofNotePins.count", { count: pinned }) : undefined;
            const domain = domainOption(t, card.domain).detail;
            const progressSummary = <ClaimProgressSummary primaryShown {...progress} detail={domain} />;
            return (
              <div className="project-canvas-card" key={card.id}>
                <Button
                  unstyled
                  {...menu}
                  ref={(element) => {
                    if (element) nodes.current.set(card.id, element);
                    else nodes.current.delete(card.id);
                  }}
                  type="button"
                  className="project-canvas-node"
                  data-claim-id={card.id}
                  data-pinned-note-count={pinned}
                  data-link-source={activeSource?.id === card.id ? "true" : undefined}
                  data-link-target={validTarget === card.id ? "true" : undefined}
                  data-moving={
                    keyboardMoving || (preview?.kind !== "idea" && preview?.id === card.id) ? "true" : undefined
                  }
                  aria-pressed={selected === card.id}
                  aria-label={card.title}
                  aria-description={[
                    progress.state ? statusText(t, card.status) : undefined,
                    progress.label,
                    activeAgentLabel,
                    progress.count ?? progress.emptyCountLabel,
                    progress.emptyCountHint,
                    domain,
                    pinLabel,
                    keyboardMoving && moveHint,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                  aria-keyshortcuts={
                    menu["aria-keyshortcuts"] +
                    (onOpenProof ? " Enter" : "") +
                    movingShortcuts +
                    (!editingDisabled && cards.length > 1 ? ` ${SHORTCUTS.linkClaim}` : "")
                  }
                  title={card.title}
                  style={{ left: at.x, top: at.y, width: WIDTH, height: HEIGHT }}
                  onClick={(event) => {
                    if (!keyboardMoving) clickCard(event, card.id);
                  }}
                  onPointerDown={(event) => startGesture(event, card.id)}
                  onBlur={() => {
                    if (keyboardMoving) setKeyboardMove(null);
                  }}
                  onKeyDown={(event) => {
                    if (event.key === SHORTCUTS.enter && event.repeat) {
                      event.preventDefault();
                      return;
                    }
                    if (keyboardMoving) {
                      moveByKey(event, moving);
                      return;
                    }
                    menu.onKeyDown(event);
                    if (
                      !event.defaultPrevented &&
                      !editingDisabled &&
                      !activeSource &&
                      event.key.toLowerCase() === "m" &&
                      !event.repeat &&
                      !event.altKey &&
                      !event.ctrlKey &&
                      !event.metaKey &&
                      !event.shiftKey
                    ) {
                      event.preventDefault();
                      beginMove(card.id);
                    }
                    if (
                      !event.defaultPrevented &&
                      !editingDisabled &&
                      !activeSource &&
                      cards.length > 1 &&
                      event.key.toUpperCase() === SHORTCUTS.linkClaim &&
                      !event.repeat &&
                      !event.altKey &&
                      !event.ctrlKey &&
                      !event.metaKey &&
                      !event.shiftKey
                    ) {
                      event.preventDefault();
                      beginLink(card.id);
                    }
                    if (
                      !event.defaultPrevented &&
                      event.key === SHORTCUTS.enter &&
                      !activeSource &&
                      onOpenProof &&
                      !event.ctrlKey &&
                      !event.metaKey &&
                      !event.altKey &&
                      !event.shiftKey
                    ) {
                      event.preventDefault();
                      cancelPendingDetails();
                      onOpenProof(card.id);
                    }
                  }}
                >
                  <span className="project-canvas-title">
                    <span className="claim-primary" title={statusText(t, card.status)}>
                      <StatusMark kind="claim" value={card.status ?? ""} />
                    </span>
                    {card.title}
                  </span>
                  {pinned ? (
                    <span className="claim-progress">
                      {progressSummary}
                      <span className="claim-progress-count" title={pinLabel}>
                        {t("proofNotePins.shortCount", { count: pinned })}
                      </span>
                    </span>
                  ) : (
                    progressSummary
                  )}
                </Button>
                {activeAgent && (
                  <a
                    className="project-canvas-agent-badge"
                    href={squadRunHref(activeAgent.runId)}
                    data-state={activeAgent.state}
                    style={{ left: at.x + WIDTH - 8, top: at.y - 10 }}
                    title={t("projectCanvas.activeAgentTitle", {
                      agent: activeAgent.agentName,
                      stage: t(`squadRun.stages.${activeAgent.stage}`),
                      issue: activeAgent.issueTitle,
                    })}
                    onPointerDown={(event) => event.stopPropagation()}
                  >
                    <StatusMark kind="job" value={activeAgent.state === "running" ? "running" : "queued"} />
                    <span>
                      {activeAgent.agentName} · {t(`squadRun.stages.${activeAgent.stage}`)}
                      {(activeAgents?.length ?? 0) > 1 ? ` +${activeAgents!.length - 1}` : ""}
                    </span>
                  </a>
                )}
                {(() => {
                  const summary = dispatchByClaim.get(card.id);
                  if (!summary || (!summary.refutedRoutes && !summary.unlockedTasks)) return null;
                  const label =
                    summary.refutedRoutes && summary.unlockedTasks
                      ? t("projectCanvas.dispatch.cardMarker", {
                          refuted: summary.refutedRoutes,
                          unlocked: summary.unlockedTasks,
                        })
                      : summary.refutedRoutes
                        ? t("projectCanvas.dispatch.cardRefuted", { count: summary.refutedRoutes })
                        : t("projectCanvas.dispatch.cardUnlocked", { count: summary.unlockedTasks });
                  return (
                    <span
                      className="project-canvas-dispatch-pill"
                      data-dispatch-claim={card.id}
                      style={{ left: at.x + WIDTH - 8, top: at.y + HEIGHT - 10 }}
                      onPointerDown={(event) => event.stopPropagation()}
                    >
                      {label}
                    </span>
                  );
                })()}
                {!editingDisabled && !moving && cards.length > 1 && (!activeSource || activeSource.id === card.id) && (
                  <Button
                    unstyled
                    type="button"
                    className="project-canvas-link-handle"
                    tabIndex={-1}
                    style={{ left: at.x + WIDTH / 2, top: at.y + HEIGHT }}
                    aria-label={t("projectCanvas.linkFrom", { title: card.title })}
                    onPointerDown={(event) => startLinkDrag(event, card.id)}
                  />
                )}
              </div>
            );
          })}
          {visibleLinks
            .filter((link) => link.relation && link.relation !== "related")
            .map((link) => {
              const mid = connect(position(link.source), position(link.target)).midpoint;
              return (
                <span
                  key={`badge:${link.source}:${link.target}`}
                  className="project-canvas-link-badge"
                  data-relation={link.relation}
                  style={{ left: mid.x, top: mid.y }}
                  aria-hidden="true"
                >
                  {t(`projectCanvas.linkRelations.${link.relation}`)}
                </span>
              );
            })}
          {ideas.map((idea) => {
            const at = ideaPosition(idea.id);
            if (!at) return null;
            const anchorTitle = idea.anchor_claim_id ? byId.get(idea.anchor_claim_id)?.title : undefined;
            const relationText = t(`projectCanvas.ideas.relations.${idea.relation}`);
            const state = t(
              idea.linked_offer_ids?.length ? "projectCanvas.ideas.offered" : "projectCanvas.ideas.unstarted",
            );
            return (
              <Button
                unstyled
                key={idea.id}
                ref={(node) => {
                  if (node) ideaNodes.current.set(idea.id, node);
                  else ideaNodes.current.delete(idea.id);
                }}
                type="button"
                className="project-canvas-idea-node"
                data-idea-id={idea.id}
                data-idea-relation={idea.relation}
                data-moving={preview?.kind === "idea" && preview.id === idea.id ? "true" : undefined}
                style={{ left: at.x, top: at.y, width: IDEA_WIDTH, minHeight: IDEA_HEIGHT }}
                aria-label={t("projectCanvas.ideas.cardLabel", {
                  relation: relationText,
                  title: idea.title,
                })}
                aria-description={[state, anchorTitle && t("projectCanvas.ideas.anchoredTo", { claim: anchorTitle })]
                  .filter(Boolean)
                  .join(" · ")}
                onPointerDown={(event) => startGesture(event, idea.id, "idea")}
                onClick={() => {
                  if (draggedCard.current === idea.id) {
                    draggedCard.current = null;
                    return;
                  }
                  onSelectIdea?.(idea);
                }}
              >
                <span
                  className="project-canvas-idea-tag"
                  title={relationText + " · " + state}
                  data-relation={idea.relation}
                >
                  {relationText} · {state}
                </span>
                <span className="project-canvas-idea-title" title={idea.title}>
                  {idea.title}
                </span>
                {idea.note && <span className="project-canvas-idea-note">{idea.note}</span>}
              </Button>
            );
          })}
          {snappedLink &&
            snappedConnection &&
            [
              { id: snappedLink.source, point: snappedConnection.start },
              { id: snappedLink.target, point: snappedConnection.end },
            ].map(({ id, point }) => (
              <span
                key={id}
                className="project-canvas-link-anchor"
                data-anchor-claim={id}
                style={{ left: point.x, top: point.y }}
                aria-hidden="true"
              />
            ))}
        </div>
        {detailPosition && linkDetails}
        {!placedCards.length &&
          !ideas.length &&
          !intakeQuery.isLoading &&
          (empty ?? <p className="project-canvas-empty">{t("notice.noClaims")}</p>)}
        {atlasOpen &&
          (atlasClaims?.length ? (
            (atlasBox || atlasOpeningBox) && (
              <AtlasMap
                claims={atlasClaims}
                claimId={selected}
                box={mapBox}
                stageWidth={size.width}
                onBox={onAtlasBox}
                onSelectClaim={reveal}
              />
            )
          ) : (
            <p className="project-canvas-atlas-status" role={atlasError ? "alert" : "status"}>
              {atlasError ?? t(atlasClaims ? "atlas.empty" : "atlas.loading")}
            </p>
          ))}
      </div>
      <div className="canvas-footer">
        <span className="canvas-status" role="status">
          {intakeQuery.data?.unavailable ? t("projectCanvas.intake.unavailable") : (foundationNotice ?? status)}
        </span>
        <CanvasZoom scale={camera.k} onZoom={zoom} onFit={() => fit(true)} />
      </div>
      {contextTarget && contextCard && (
        <ContextMenu
          anchor={contextTarget.anchor}
          label={t("graphActions.forTarget", { title: contextCard.title })}
          groups={claimActions(contextCard.id, linkAction(contextCard.id), moveAction(contextCard.id))}
          onDismiss={dismissContextMenu}
        />
      )}
    </div>
  );
}
