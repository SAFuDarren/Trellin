import { useMemo, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import type { ActiveClaimAgent, ProjectCanvasIntake, ProjectClaim } from "./claims.generated";

export type {
  ActiveClaimAgent,
  ClaimAssurance,
  ObligationCount,
  ProjectCanvasIntake,
  ProjectClaim,
  ProjectIntakeItem,
} from "./claims.generated";
import { useOptimisticMutation } from "./optimisticMutation";

type Point = { x: number; y: number };
export const LINK_RELATIONS = ["related", "depends_on", "extends", "corollary", "potential_link"] as const;
export type LinkRelation = (typeof LINK_RELATIONS)[number];
export type ResearchLink = { source: string; target: string; directed?: boolean; relation?: LinkRelation };
export type ProjectCanvasLayout = { positions: Record<string, Point>; links: ResearchLink[] };

export const IDEA_RELATIONS = ["extension", "corollary", "potential_link", "note"] as const;
export type IdeaRelation = (typeof IDEA_RELATIONS)[number];
export type CanvasIdea = {
  id: string;
  title: string;
  note: string;
  relation: IdeaRelation;
  anchor_claim_id: string | null;
  related_claim_ids: string[];
  proof_node_id?: string | null;
  x: number | null;
  y: number | null;
  updated_at: string;
  revision?: number;
  archived?: boolean;
  linked_offer_ids?: string[];
};
export type CanvasIdeaOperation =
  | {
      action: "create";
      title: string;
      note?: string;
      relation?: IdeaRelation;
      anchor_claim_id?: string | null;
      related_claim_ids?: string[];
      proof_node_id?: string | null;
      x?: number | null;
      y?: number | null;
    }
  | {
      action: "update";
      id: string;
      revision?: number;
      title?: string;
      note?: string;
      relation?: IdeaRelation;
      anchor_claim_id?: string | null;
      related_claim_ids?: string[];
      proof_node_id?: string | null;
      x?: number | null;
      y?: number | null;
    }
  | { action: "archive" | "unarchive"; id: string; revision?: number }
  | { action: "link-offer"; id: string; offer_id: string }
  | { action: "move"; id: string; x: number; y: number }
  | { action: "delete"; id: string };

export function linkOfferToIdea(session: string, id: string, offerId: string) {
  return api<{ ideas: CanvasIdea[]; idea?: CanvasIdea }>(session, `${PATH}/ideas`, {
    data: { action: "link-offer", id, offer_id: offerId } satisfies CanvasIdeaOperation,
  });
}
export type ProjectFoundation = {
  id: string;
  kind: "definition" | "hypothesis";
  title: string;
  status: "current" | "stale" | "retired";
  reference: { basis_version_id: string; version: number; sha256: string };
};
export type ProjectBasisEdge = { source: string; target: string };
export type ProjectCanvasFoundations = { nodes: ProjectFoundation[]; edges: ProjectBasisEdge[] };
export type ProjectCanvasOperation =
  | ({ action: "move"; id: string } & Point)
  | ({ action: "link" | "unlink" } & ResearchLink)
  | { action: "reset-layout" };

const PATH = "/api/project-canvas";
const EMPTY: ProjectCanvasLayout = { positions: {}, links: [] };

export function isDirectedResearchLink(link: ResearchLink): boolean {
  return link.directed === true;
}

export function orderedResearchLink({ source, target }: ResearchLink): ResearchLink {
  return source < target ? { source, target } : { source: target, target: source };
}

export function sameResearchLink(a: ResearchLink | null, b: ResearchLink): boolean {
  return !!a && ((a.source === b.source && a.target === b.target) || (a.source === b.target && a.target === b.source));
}

function preview(layout: ProjectCanvasLayout, operation: ProjectCanvasOperation): ProjectCanvasLayout {
  if (operation.action === "reset-layout") {
    return { ...layout, positions: {} };
  }
  if (operation.action === "move") {
    return { ...layout, positions: { ...layout.positions, [operation.id]: { x: operation.x, y: operation.y } } };
  }
  const directed = operation.directed !== false;
  const link: ResearchLink = directed
    ? {
        source: operation.source,
        target: operation.target,
        directed: true,
        ...(operation.relation ? { relation: operation.relation } : {}),
      }
    : {
        ...orderedResearchLink(operation),
        directed: false,
        ...(operation.relation ? { relation: operation.relation } : {}),
      };
  const others = layout.links.filter((candidate) => !sameResearchLink(candidate, link));
  return { ...layout, links: operation.action === "link" ? [...others, link] : others };
}

export function useProjectCanvasActiveAgents(session: string, enabled: boolean) {
  return useQuery({
    queryKey: ["project-canvas-active-agents", session],
    queryFn: ({ signal }) => api<{ agents: ActiveClaimAgent[] }>(session, `${PATH}/active-agents`, { signal }),
    enabled,
    retry: false,
  });
}

export type DispatchAttempt = {
  id?: string;
  generation?: number;
  status?: string;
  outcome?: string | null;
  agent_name?: string | null;
  provider?: string | null;
  delivery_sha256?: string | null;
  receipt_id?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
};

export type DispatchTask = {
  id: string;
  route_key: string;
  goal_summary?: string | null;
  status: string;
  agent_name?: string | null;
  blocker_reason?: string | null;
  attempts?: DispatchAttempt[];
};

export type DispatchRoute = {
  route_key: string;
  title?: string | null;
  status: string;
  status_reason?: string | null;
  refutation_receipt_id?: string | null;
  refutation_target?: string | null;
};

export type DispatchEvent = {
  seq: number;
  event_type: string;
  route_key?: string | null;
  task_id?: string | null;
  blocker_id?: string | null;
  receipt_id?: string | null;
  reason?: string | null;
  occurred_at?: string | null;
};

export type DispatchSharedResult = {
  id: string;
  summary?: string | null;
  receipt_id?: string | null;
  retracted?: boolean;
};

export type DispatchRunSnapshot = {
  run: {
    id: string;
    claim_id?: string | null;
    status: string;
    created_at?: string | null;
  };
  routes: DispatchRoute[];
  tasks: DispatchTask[];
  shared_results?: DispatchSharedResult[];
  events?: DispatchEvent[];
  tried_routes_ledger?: {
    tried_routes: Array<{
      route_key: string;
      title?: string | null;
      status: string;
      reason?: string | null;
      refutation_receipt_id?: string | null;
      refutation_target?: string | null;
    }>;
    reusable_results: DispatchSharedResult[];
    counts: { tried_routes: number; reusable_results: number };
  };
  replayed?: {
    open_blockers: Array<{
      id: string;
      kind?: string | null;
      goal_summary?: string | null;
      reason?: string | null;
      repeat_count?: number;
    }>;
    open_blocker_count: number;
    resolved_blocker_count: number;
    verified_task_ids: string[];
    unlocked_counts: Record<string, number>;
    refuted_routes: Record<
      string,
      { route_key: string; task_id?: string | null; receipt_id?: string | null; reason?: string | null }
    >;
    needs_recheck_task_ids: string[];
    unknown_outcome_task_ids: string[];
    event_count: number;
  };
};

export type ProjectCanvasDispatch = {
  available: boolean;
  runs: DispatchRunSnapshot[];
};

export const projectCanvasDispatchKey = (session: string) => ["project-canvas-dispatch", session] as const;

export function useProjectCanvasDispatch(session: string, enabled: boolean) {
  return useQuery({
    queryKey: projectCanvasDispatchKey(session),
    queryFn: ({ signal }) => api<ProjectCanvasDispatch>(session, `${PATH}/dispatch`, { signal }),
    enabled,
    retry: false,
  });
}

export function useProjectCanvasClaims(session: string, enabled: boolean) {
  return useQuery({
    queryKey: ["project-canvas-claims", session],
    queryFn: ({ signal }) => api<{ claims: ProjectClaim[] }>(session, `${PATH}/claims`, { signal }),
    enabled,
    retry: false,
  });
}

export function useProjectCanvasFoundations(session: string, enabled: boolean) {
  return useQuery({
    queryKey: ["project-canvas-foundations", session],
    queryFn: ({ signal }) => api<ProjectCanvasFoundations>(session, `${PATH}/foundations`, { signal }),
    enabled,
    retry: false,
  });
}

export function useProjectCanvasIntake(session: string, enabled: boolean) {
  return useQuery({
    queryKey: ["project-canvas-intake", session],
    queryFn: ({ signal }) =>
      api<{ intake: ProjectCanvasIntake | null; unavailable?: boolean }>(session, `${PATH}/intake`, { signal }),
    enabled,
    retry: false,
  });
}

export function useProjectCanvas(session: string, enabled: boolean) {
  const key = ["project-canvas", session];
  const busy = useRef(false);
  const lastOperation = useRef<{
    operation: ProjectCanvasOperation;
    onSaved?: (layout: ProjectCanvasLayout) => void;
  } | null>(null);
  const index = useProjectCanvasClaims(session, enabled);
  const canvas = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => api<ProjectCanvasLayout>(session, PATH, { signal }),
    enabled,
    retry: false,
  });
  const save = useOptimisticMutation<ProjectCanvasLayout, ProjectCanvasOperation>({
    queryKey: key,
    mutationFn: (change) => api<ProjectCanvasLayout>(session, PATH, { data: change }),
    optimisticUpdate: (current, change) => preview(current ?? EMPTY, change),
    invalidateOnSettle: false,
    onSuccess: () => {
      lastOperation.current = null;
    },
    onSettled: () => {
      busy.current = false;
    },
  });
  const restore = useOptimisticMutation<ProjectCanvasLayout, Record<string, Point>>({
    queryKey: key,
    mutationFn: async (positions) => {
      let latest = canvas.data ?? EMPTY;
      for (const [id, point] of Object.entries(positions)) {
        latest = await api<ProjectCanvasLayout>(session, PATH, {
          data: { action: "move", id, x: point.x, y: point.y },
        });
      }
      return latest;
    },
    optimisticUpdate: (current, positions) => ({ ...(current ?? EMPTY), positions: { ...positions } }),
    invalidateOnSettle: false,
    onSettled: () => {
      busy.current = false;
    },
  });
  return {
    claims: index.data?.claims,
    loadingClaims: index.isPending,
    layout: canvas.data ?? EMPTY,
    loading: canvas.isPending,
    saving: save.isPending || restore.isPending,
    loadError: canvas.error,
    indexError: index.error,
    saveError: save.error || restore.error,
    canRetry: Boolean(save.error && lastOperation.current),
    reload: () => {
      lastOperation.current = null;
      save.reset();
      restore.reset();
      void index.refetch();
      void canvas.refetch();
    },
    dismissError: () => {
      lastOperation.current = null;
      save.reset();
      restore.reset();
    },
    apply: (operation: ProjectCanvasOperation, onSaved?: (layout: ProjectCanvasLayout) => void) => {
      if (!canvas.isSuccess || busy.current) return;
      busy.current = true;
      lastOperation.current = { operation, onSaved };
      save.mutate(operation, { onSuccess: onSaved });
    },
    retryLast: () => {
      const pending = lastOperation.current;
      if (!pending || !canvas.isSuccess || busy.current) return;
      busy.current = true;
      save.mutate(pending.operation, { onSuccess: pending.onSaved });
    },
    restorePositions: (positions: Record<string, Point>, onSaved?: (layout: ProjectCanvasLayout) => void) => {
      if (!canvas.isSuccess || busy.current || Object.keys(positions).length === 0) return;
      busy.current = true;
      restore.mutate(positions, { onSuccess: onSaved });
    },
  };
}

export const projectCanvasIdeasKey = (session: string) => ["project-canvas-ideas", session];

export function useProjectCanvasIdeas(session: string, enabled: boolean) {
  const key = projectCanvasIdeasKey(session);
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => api<{ ideas: CanvasIdea[] }>(session, `${PATH}/ideas`, { signal }),
    refetchOnMount: "always",
    enabled,
    retry: false,
  });
  const save = useOptimisticMutation<
    { ideas: CanvasIdea[] },
    CanvasIdeaOperation,
    { ideas: CanvasIdea[]; idea?: CanvasIdea }
  >({
    queryKey: key,
    mutationFn: (change) => api<{ ideas: CanvasIdea[]; idea?: CanvasIdea }>(session, `${PATH}/ideas`, { data: change }),
    optimisticUpdate: (current, operation) => {
      if (operation.action !== "move" || !current) return undefined;
      return {
        ideas: current.ideas.map((item) =>
          item.id === operation.id ? { ...item, x: operation.x, y: operation.y } : item,
        ),
      };
    },
    applyResult: (result) => ({ ideas: result.ideas }),
    invalidateOnSettle: false,
    invalidateKeys: (operation) =>
      ["archive", "unarchive", "delete"].includes(operation.action) ? [["idea-visibility", session]] : [],
  });
  const ideas = Array.isArray(query.data?.ideas) ? query.data.ideas : [];
  return {
    ideas,
    refreshed: query.isSuccess && query.isFetchedAfterMount,
    loading: query.isPending,
    saving: save.isPending,
    error: query.error || save.error,
    apply: (operation: CanvasIdeaOperation) => save.mutateAsync(operation),
  };
}

type IdeaVisibility = { available: boolean; visible: boolean; hidden_ids: string[] };
const visibilityKey = (session: string, workspace?: string) => ["idea-visibility", session, workspace];

export function useIdeaVisibility(session: string, workspace?: string) {
  const key = visibilityKey(session, workspace);
  const snapshot = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => api<IdeaVisibility>(session, PATH + "/ideas?view=visibility", { signal }),
    refetchOnMount: "always",
    retry: false,
    gcTime: 0,
  });
  const save = useOptimisticMutation<
    IdeaVisibility,
    { session: string; workspace?: string; visible: boolean; id?: string }
  >({
    queryKey: (change) => visibilityKey(change.session, change.workspace),
    mutationFn: ({ session, visible, id }) =>
      api<IdeaVisibility>(session, PATH + "/ideas", { data: { action: "visibility", visible, id } }),
    optimisticUpdate: (current, change) => {
      if (!current) return undefined;
      if (!change.id) return { ...current, visible: change.visible };
      const hidden = new Set(current.hidden_ids);
      if (change.visible) hidden.delete(change.id);
      else hidden.add(change.id);
      return { ...current, hidden_ids: [...hidden] };
    },
    invalidateOnSettle: false,
  });
  const data = snapshot.isSuccess && snapshot.isFetchedAfterMount ? snapshot.data : undefined;
  return {
    available: Boolean(data?.available),
    visible: data?.visible === true,
    hidden: useMemo(() => new Set(data?.hidden_ids ?? []), [data?.hidden_ids]),
    busy: save.isPending,
    failed: save.isError || snapshot.isError,
    change: (visible: boolean, id?: string) => {
      if (data?.available && !save.isPending) save.mutate({ session, workspace, visible, id });
    },
  };
}

export type IdeaLayer = ReturnType<typeof useIdeaVisibility>;
