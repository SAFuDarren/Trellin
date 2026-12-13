import { createElement, useEffect, useState } from "react";
import { queryOptions, useQueries, useQuery } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import type { AgentWorkSummary } from "../api/agentWork";
import { api } from "../api/client";
import type { ConversationSummary } from "../api/conversations";
import { useProjectCanvasClaims } from "../api/projectCanvas";
import { useAtlas, useClaimGraph, type InboxItem, type LibraryItem } from "../api/sections";
import { useTeamAgents, type TeamAgent } from "../api/teamAgents";
import { workspaceId as isWorkspaceId } from "../api/workspaceEvents";
import type { FloatingGroup, FloatingOption } from "../components/FloatingControls";
import { WorkbenchIcon } from "../components/Icons";
import { domainOption } from "../workbench/domains";
import { itemName } from "../workbench/libraryText";
import { nodeTitle, normalizeReferenceCode } from "../workbench/text";
import type { GraphNode } from "../workbench/types";
import { paletteQuery, type PaletteScope } from "./paletteQuery";
import { GOAL_REVIEW_ROUTE, reviewItemKindLabel, reviewResultName } from "./reviewItems";
import type { Section } from "./route";
import { paletteDestinations } from "./spaces";
import { describeAgentTask } from "./workDescriptions";

type ClarificationFollowup = { id: string; title: string; status: "answered" | "ready"; waiting_since: string };

export type PaletteRecordEntry = {
  id: string;
  label: string;
  detail?: string;
  searchText?: string;
  section: Section;
  sub?: string;
};

/** #299: format current-project Agent tasks for command palette search (by title or exact record ID). */
export function buildAgentTaskPaletteEntries({
  tasks,
  agents,
  queryText,
  t,
}: {
  tasks: readonly AgentWorkSummary[];
  agents: ReadonlyMap<string, TeamAgent>;
  queryText: string;
  t: TFunction;
}): PaletteRecordEntry[] {
  const needle = queryText.trim().toLowerCase();
  return tasks.map((task) => {
    const described = describeAgentTask(t, task, { agents });
    const exactId = Boolean(needle) && needle === task.id.toLowerCase();
    return {
      id: "task:" + task.id,
      label: described.what,
      detail: [described.actor, described.stateLabel].filter(Boolean).join(" · ") || undefined,
      searchText: [described.kindLabel, exactId ? task.id : ""].filter(Boolean).join(" ") || undefined,
      section: "agent-work",
      sub: task.id,
    };
  });
}

/** #299: format current-project review items for command palette search (by claim, declaration, or exact record ID). */
export function buildReviewPaletteEntries({
  items,
  followups = [],
  queryText,
  t,
}: {
  items: readonly InboxItem[];
  followups?: readonly ClarificationFollowup[];
  queryText: string;
  t: TFunction;
}): PaletteRecordEntry[] {
  const needle = queryText.trim().toLowerCase();
  const seen = new Set<string>();
  const combined: InboxItem[] = [];
  for (const item of items) {
    const key = `${item.kind}:${item.item_id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    combined.push(item);
  }
  for (const followup of followups) {
    const key = `clarify_formalization:${followup.id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    combined.push({
      item_id: followup.id,
      kind: "clarify_formalization",
      claim_id: null,
      claim_title: followup.title,
      waiting_since: followup.waiting_since,
      question: "",
      detail: { clarification_status: followup.status },
      priority: 1,
    });
  }
  return combined.map((item) => {
    const kindLabel = reviewItemKindLabel(t, item);
    const resultName = reviewResultName(item);
    const ownTitle = typeof item.detail?.title === "string" ? item.detail.title.trim() : "";
    const declaration = typeof item.detail?.declaration === "string" ? item.detail.declaration.trim() : "";
    const label = resultName || item.claim_title || ownTitle || kindLabel;
    const claimDetail = item.claim_title && item.claim_title !== label ? item.claim_title : "";
    const exactId = Boolean(needle) && needle === item.item_id.toLowerCase();
    const isSquadRun = item.kind === "review_squad_run";
    return {
      id: `review:${item.kind}:${item.item_id}`,
      label,
      detail: [claimDetail, kindLabel].filter(Boolean).join(" · ") || undefined,
      searchText:
        [declaration, ownTitle, item.claim_title, kindLabel, exactId ? item.item_id : ""].filter(Boolean).join(" ") ||
        undefined,
      section: isSquadRun ? "agent-work" : "review",
      sub: isSquadRun
        ? `research-issues/run/${item.item_id}`
        : (item.kind === "choose_conjecture" ? GOAL_REVIEW_ROUTE : "") + item.item_id,
    };
  });
}

const REFERENCE = /^[A-Z][A-Z0-9]{1,11}(?:-[0-9]{1,10})?$/;
const REFERENCE_ID = "reference:";
const NODE_ID = "node:";
const RECENT_LIMIT = 6;
const EMPTY_RECENTS: readonly string[] = [];
type ResolvedReference = { claim_id: string; node_id: string | null };

function readRecents(key: string | undefined): readonly string[] {
  if (!key) return EMPTY_RECENTS;
  try {
    const data: unknown = JSON.parse(window.localStorage.getItem(key) ?? "null");
    return Array.isArray(data) ? data.filter((id): id is string => typeof id === "string").slice(0, RECENT_LIMIT) : [];
  } catch {
    return EMPTY_RECENTS;
  }
}

export function usePaletteResults({
  session,
  workspaceId,
  claimId,
  query,
  enabled,
  conversations = [],
  conversationsPending,
  tasks,
  tasksPending = false,
  reviewItems,
  followups,
  reviewsPending = false,
  t,
  open,
  go,
}: {
  session: string;
  workspaceId?: string | null;
  claimId?: string | null;
  query: string;
  enabled: boolean;
  conversations?: readonly ConversationSummary[];
  conversationsPending: boolean;
  tasks?: readonly AgentWorkSummary[];
  tasksPending?: boolean;
  reviewItems?: readonly InboxItem[];
  followups?: readonly ClarificationFollowup[];
  reviewsPending?: boolean;
  t: TFunction;
  open: (claimId: string, nodeId?: string) => void;
  go: (section: Section, sub?: string) => void;
}): { groups: FloatingGroup[]; isLoading: boolean; scoped: boolean } {
  const project = isWorkspaceId(workspaceId) ? workspaceId : undefined;
  const key = project ? "trellin-palette-recent:" + project : undefined;
  const [stored, setStored] = useState(() => ({ session, project, ids: readRecents(key) }));
  const ids = !enabled
    ? EMPTY_RECENTS
    : stored.session === session && stored.project === project
      ? stored.ids
      : readRecents(key);
  const { scope, text } = paletteQuery(query);
  // Copied prose can contain a typographic dash. Send the resolver its canonical ASCII query.
  const code = enabled && scope !== "agents" ? normalizeReferenceCode(text).replace(/[‐‑‒–—−－]/g, "-") : "";
  const exact = REFERENCE.test(code) ? code : "";
  const [settledReference, setSettledReference] = useState("");
  useEffect(() => {
    if (!enabled || !exact) return;
    const timer = window.setTimeout(() => setSettledReference(exact), 160);
    return () => window.clearTimeout(timer);
  }, [enabled, exact]);

  const claims = useProjectCanvasClaims(session, enabled);
  const searchNodes = enabled && scope !== "agents" && (Boolean(text) || ids.some((id) => id.startsWith(NODE_ID)));
  const atlas = useAtlas(session, searchNodes);
  const snapshot = useClaimGraph(session, claimId ?? null, searchNodes);
  const library = useQuery({
    queryKey: ["library", session, project],
    queryFn: ({ signal }) => api<{ items: LibraryItem[] }>(session, "/api/library", { signal }),
    enabled,
    retry: false,
  });
  const agents = useTeamAgents(session, enabled);

  const recentReferences = ids
    .filter((id) => id.startsWith(REFERENCE_ID))
    .map((id) => id.slice(REFERENCE_ID.length))
    .filter((reference) => REFERENCE.test(reference));
  const codes = [...new Set([...(exact && exact === settledReference ? [exact] : []), ...recentReferences])];
  const references = useQueries({
    queries: codes.map((reference) =>
      queryOptions({
        queryKey: ["palette-reference", session, project, reference],
        queryFn: ({ signal }) =>
          api<ResolvedReference>(session, "/api/claim-code?" + new URLSearchParams({ code: reference }), { signal }),
        enabled,
        retry: false,
      }),
    ),
  });
  if (!enabled) return { groups: [], isLoading: false, scoped: false };

  function remember(id: string) {
    const next = [id, ...ids.filter((item) => item !== id)].slice(0, RECENT_LIMIT);
    setStored({ session, project, ids: next });
    if (!key) return;
    try {
      window.localStorage.setItem(key, JSON.stringify(next));
    } catch {
      // Keep the list available for this session when local storage is disabled.
    }
  }

  function result(id: string, label: string, action: () => void, detail?: string, searchText?: string): FloatingOption {
    return {
      id,
      label,
      detail,
      searchText,
      onSelect: () => {
        remember(id);
        action();
      },
    };
  }

  const currentClaims = claims.data?.claims ?? [];
  const claimTitles = new Map(currentClaims.map((claim) => [claim.id, claim.title || t("sidebar.untitled")]));
  const indexedClaims = atlas.data?.claims ?? [];
  const currentNodes =
    snapshot.data?.claim.id === claimId ? snapshot.data?.nodes : indexedClaims.find(({ id }) => id === claimId)?.nodes;
  const resolved = references[codes.indexOf(exact)]?.data;
  function proofNodes(id: string, nodes: readonly GraphNode[]): FloatingOption[] {
    const title = claimTitles.get(id);
    if (!title) return [];
    return nodes.flatMap((node) => {
      const optionId = NODE_ID + id + ":" + node.id;
      if ((!text && !ids.includes(optionId)) || (resolved?.claim_id === id && resolved.node_id === node.id)) return [];
      const label = nodeTitle(t, node, { full: true });
      const detail = [title, node.code].filter(Boolean).join(" · ");
      return [
        {
          ...result(optionId, label, () => open(id, node.id), detail),
          matchText: [label, node.title, node.citation, node.code].filter(Boolean).join(" "),
        },
      ];
    });
  }
  const agentById = new Map((agents.data?.agents ?? []).map((agent) => [agent.id, agent]));
  const agentNames = new Map((agents.data?.agents ?? []).map((agent) => [agent.id, agent.name]));
  const taskEntries = buildAgentTaskPaletteEntries({
    tasks: tasks ?? [],
    agents: agentById,
    queryText: text,
    t,
  });
  const reviewEntries = buildReviewPaletteEntries({
    items: reviewItems ?? [],
    followups: followups ?? [],
    queryText: text,
    t,
  });
  const firstConversationByAgent = new Map<string, string>();
  conversations.forEach(({ id, agent_id }) => {
    if (agent_id && !firstConversationByAgent.has(agent_id)) firstConversationByAgent.set(agent_id, id);
  });
  const groups: (FloatingGroup & { scope?: PaletteScope; icon: string })[] = [
    {
      scope: "claims",
      icon: "proof",
      label: t("palette.references"),
      options: codes.flatMap((reference, index) => {
        const data = references[index]?.data;
        const title = data && claimTitles.get(data.claim_id);
        if (!data || !title) return [];
        return [
          result(
            REFERENCE_ID + reference,
            reference,
            () => open(data.claim_id, data.node_id ?? undefined),
            title,
            reference === exact ? text : undefined,
          ),
        ];
      }),
    },
    {
      scope: "claims",
      icon: "claims",
      label: t("palette.claims"),
      options: currentClaims.map(({ id, domain }) => {
        const { detail, searchText } = domainOption(t, domain);
        return result("claim:" + id, claimTitles.get(id)!, () => open(id), detail, searchText);
      }),
    },
    {
      icon: "library",
      label: t("palette.library"),
      options: (library.data?.items ?? []).map((item) =>
        result(
          "library:" + item.id,
          itemName(t, item),
          () => go("library", "~" + item.id),
          item.logical_key,
          [item.natural, item.lean, item.formula].filter(Boolean).join(" "),
        ),
      ),
    },
    {
      scope: "claims",
      icon: "proof",
      label: t("palette.currentProofNodes"),
      options: claimId ? proofNodes(claimId, currentNodes ?? []) : [],
    },
    {
      scope: "claims",
      icon: "proof",
      label: t("palette.otherProofNodes"),
      options: indexedClaims.flatMap(({ id, nodes }) => (id === claimId ? [] : proofNodes(id, nodes))),
    },
    {
      icon: "chat",
      label: t("palette.conversations"),
      options: conversations.map(({ id, title, agent_id }) =>
        result("conversation:" + id, title, () => go("chat", id), agentNames.get(agent_id ?? "")),
      ),
    },
    {
      scope: "agents",
      icon: "team",
      label: t("palette.agents"),
      options: (agents.data?.agents ?? []).map(({ id, name, description }) =>
        result(
          "agent:" + id,
          name,
          () => go("chat", firstConversationByAgent.get(id) ?? "employee/" + id),
          undefined,
          description,
        ),
      ),
    },
    {
      icon: "work",
      label: t("palette.agentTasks"),
      options: taskEntries.map((entry) =>
        result(entry.id, entry.label, () => go(entry.section, entry.sub), entry.detail, entry.searchText),
      ),
    },
    {
      icon: "review",
      label: t("palette.reviews"),
      options: reviewEntries.map((entry) =>
        result(entry.id, entry.label, () => go(entry.section, entry.sub), entry.detail, entry.searchText),
      ),
    },
  ];
  const destinationGroup: FloatingGroup & { scope?: PaletteScope; icon?: string } = {
    label: t("palette.places"),
    options: paletteDestinations(t).map((destination) => ({
      ...result(
        destination.id,
        destination.label,
        () => go(destination.section, destination.sub),
        destination.detail,
        destination.searchText,
      ),
      icon: createElement(WorkbenchIcon, { name: destination.icon }),
    })),
  };
  const scopedGroups = [...groups, destinationGroup]
    .filter((group) => !scope || group.scope === scope)
    .map(({ label, icon, options }) => {
      if (!icon) return { label, options };
      const glyph = createElement(WorkbenchIcon, { name: icon });
      return { label, options: options.map((option) => ({ ...option, icon: glyph })) };
    });
  const byId = new Map(scopedGroups.flatMap(({ options }) => options.map((option) => [option.id, option])));
  // Once searching, proof nodes stay grouped in claim order even when previously visited.
  const visibleRecents = text ? ids.filter((id) => !id.startsWith(NODE_ID)) : ids;
  const recent = new Set(visibleRecents);
  return {
    groups: [
      { label: t("palette.recent"), options: visibleRecents.flatMap((id) => byId.get(id) ?? []) },
      ...scopedGroups.map((group) => ({ ...group, options: group.options.filter(({ id }) => !recent.has(id)) })),
    ],
    scoped: Boolean(scope),
    isLoading:
      claims.isPending ||
      library.isPending ||
      conversationsPending ||
      agents.isPending ||
      tasksPending ||
      reviewsPending ||
      (searchNodes && (atlas.isPending || (Boolean(claimId) && snapshot.isPending))) ||
      Boolean(exact && (exact !== settledReference || references[codes.indexOf(exact)]?.isPending)),
  };
}
