import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAgentWork } from "./api/agentWork";
import { useConversations } from "./api/conversations";
import { LiveWorkspaceUpdates, WORKSPACE_WRITES } from "./api/liveUpdates";
import { useReleaseUpdates } from "./api/releaseUpdates";
import { useProjectCanvasActiveAgents, useProjectCanvasClaims } from "./api/projectCanvas";
import { useProofTask } from "./api/proofTask";
import { useAtlas, useClaims, useInbox, useTeam } from "./api/sections";
import { useTeamAgents } from "./api/teamAgents";
import { workspaceEventCursor, workspaceId } from "./api/workspaceEvents";
import { AgentChatDock, type AgentChatRequest } from "./components/AgentChatDock";
import type { ConversationStarterScope } from "./components/ConversationRecipients";
import { CommandPalette } from "./components/CommandPalette";
import { Rail } from "./components/Rail";
import { SpaceCounts } from "./components/SectionLayout";
import { ReleaseUpdateNotice } from "./components/ReleaseUpdateNotice";
import { ShortcutSheet } from "./components/ShortcutSheet";
import { WorkspaceActivityList } from "./components/WorkspaceActivity";
import { ConversationEditors } from "./shell/ConversationEditors";
import { usePaletteResults } from "./shell/paletteResults";
import { useRoute, workbenchSub } from "./shell/route";
import { destinationHref, spaceOf } from "./shell/spaces";
import {
  canNavigateWork,
  pinKey,
  usePinnedWork,
  shownWaiting,
  waitingItems,
  waitingReadStatus,
  type WaitingKind,
  WorkContext,
  type PeekTarget,
  type WorkContextValue,
} from "./shell/workContext";
import { CLAIM_VIEWS, inClaimView } from "./workbench/claimBoard";
import { claimCode } from "./workbench/text";
import { WorkspaceEventFeed, type WorkspaceConnection } from "./shell/WorkspaceEventFeed";
import { buildWorkspaceActivity, type ActivityState } from "./shell/workspaceActivity";
import { refreshWorkspaceQuery, workspaceEventQueries } from "./shell/workspaceEventQueries";
import { SHORTCUTS } from "./shortcuts";
import { Workbench, type Focus, type WorkbenchPosition } from "./Workbench";
import { graphAction, type ProjectActionRequest } from "./workbench/actions";
import { buildClaimProgress } from "./workbench/claimProgress";
import { resetLayout } from "./workbench/useLayout";

const AgentWorkPage = lazy(() => import("./pages/AgentWorkPage").then((m) => ({ default: m.AgentWorkPage })));
const WorkResultsPage = lazy(() => import("./pages/WorkResultsPage").then((m) => ({ default: m.WorkResultsPage })));
const ClaimsPage = lazy(() => import("./pages/ClaimsPage").then((m) => ({ default: m.ClaimsPage })));
const ConversationsPage = lazy(() =>
  import("./pages/ConversationsPage").then((m) => ({ default: m.ConversationsPage })),
);
const GalleryPage = lazy(() => import("./pages/GalleryPage").then((m) => ({ default: m.GalleryPage })));
const HelpPage = lazy(() => import("./pages/HelpPage").then((m) => ({ default: m.HelpPage })));
const LearningPage = lazy(() => import("./pages/LearningPage").then((m) => ({ default: m.LearningPage })));
const LibraryPage = lazy(() => import("./pages/LibraryPage").then((m) => ({ default: m.LibraryPage })));
const ProgressPage = lazy(() => import("./pages/ProgressPage").then((m) => ({ default: m.ProgressPage })));
const ReviewPage = lazy(() => import("./pages/ReviewPage").then((m) => ({ default: m.ReviewPage })));
const SettingsPage = lazy(() => import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage })));
const TeamPage = lazy(() => import("./pages/TeamPage").then((m) => ({ default: m.TeamPage })));
const WorkPeek = lazy(() => import("./components/WorkPeek").then((m) => ({ default: m.WorkPeek })));

function subscribeHash(callback: () => void) {
  window.addEventListener("hashchange", callback);
  return () => window.removeEventListener("hashchange", callback);
}

function readIsGallery() {
  const hash = window.location.hash;
  return hash === "#gallery" || hash.startsWith("#gallery/");
}

/** The function rail on the left and the page it selects. */
export function Shell({ session }: { session: string }) {
  const { t } = useTranslation();
  const [route, go, setWorkbenchAddress] = useRoute();
  const isGallery = useSyncExternalStore(subscribeHash, readIsGallery, () => false);
  const { section, sub } = route;
  const showsClaims = section === "claims";
  const showsActivity = section === "agent-work" && sub === "activity";
  // #345: the Inbox's list is retired; its old address opens Work, where Needs you lists what waits.
  const showsInbox = section === "agent-work" && sub === "inbox";
  useEffect(() => {
    if (showsInbox) go("claims");
  }, [showsInbox, go]);
  // #326: every Work page shows the Work panel, which counts claims and lists what waits for you.
  const inWork = spaceOf(section)?.id === "work";
  const showsClaimProgress = section === "workbench" || showsClaims || inWork;
  const releaseUpdates = useReleaseUpdates(session);
  const queries = useQueryClient();
  const [connection, setConnection] = useState<WorkspaceConnection | null>(null);
  const sessionConnection = connection?.session === session ? connection : null;
  const inbox = useInbox(session, sessionConnection?.live);
  const eventFeed = inbox.data?.workspace_events;
  const workspace = eventFeed?.workspace_id;
  const workWorkspace =
    workspace ?? inbox.data?.review_identity?.workspace_id ?? inbox.data?.clarification_review?.workspace_id;
  const head = eventFeed?.cursor;
  const comprehensive = eventFeed?.coverage === WORKSPACE_WRITES;
  const live = comprehensive && sessionConnection?.workspace === workspace && Boolean(sessionConnection?.live);
  const team = useTeam(session, live);
  const agentWorkList = useAgentWork(session, live);
  const conversations = useConversations(session, undefined, live);
  const activityAgents = useTeamAgents(session, showsActivity || inWork);
  const [activityFilter, setActivityFilter] = useState<ActivityState | "all">("all");
  const activityLoading = team.isPending || agentWorkList.isPending || conversations.isPending || inbox.isPending;
  const activityUnavailable = team.isError || agentWorkList.isError || conversations.isError || inbox.isError;
  const activity = useMemo(
    () =>
      buildWorkspaceActivity({
        jobs: team.data?.jobs,
        tasks: agentWorkList.data?.tasks,
        threads: conversations.data?.threads,
        items: inbox.data?.items,
        followups: inbox.data?.clarification_review?.followups,
      }),
    [team.data, agentWorkList.data, conversations.data, inbox.data],
  );
  const atlas = useAtlas(session, showsClaims || inWork);
  const workClaims = useClaims(session, inWork);
  const pinScope = workWorkspace ?? session;
  const [pinnedRecords, toggleRecordPin] = usePinnedWork(pinScope);
  const [peekState, setPeekState] = useState<{ session: string; target: PeekTarget; route: typeof route } | null>(null);
  const peekOrigin = useRef<HTMLElement | null>(null);
  const peek =
    inWork && peekState?.session === session && (peekState.target.kind === "waiting" || peekState.route === route)
      ? peekState.target
      : null;
  const [waitingFilter, setWaitingFilter] = useState<{ session: string; kind: WaitingKind } | null>(null);
  const projectClaims = useProjectCanvasClaims(session, showsClaimProgress);
  const [focus, setFocus] = useState<Focus | null>(null);
  const [chatRequest, setChatRequest] = useState<{ session: string; value: AgentChatRequest } | null>(null);
  const [chatSelection, setChatSelection] = useState<{ session: string; scope: ConversationStarterScope } | null>(null);
  const saveChatStarterScope = useCallback(
    (scope: ConversationStarterScope) => setChatSelection({ session, scope }),
    [session],
  );
  const [palette, setPalette] = useState<{ session: string; query: string } | null>(null);
  const [shortcutSheetOpen, setShortcutSheetOpen] = useState(false);
  const [projectAction, setProjectAction] = useState<{ session: string; request: ProjectActionRequest } | null>(null);
  const [lastWorkbench, setLastWorkbench] = useState<{ session: string; position: WorkbenchPosition } | null>(null);
  const position = lastWorkbench?.session === session ? lastWorkbench.position : undefined;
  // Only the selected claim needs the detailed proof-task read. The indexes cover the rest of the map.
  const proofClaimId = peek?.kind === "claim" ? peek.id : position?.claimId;
  const proofTask = useProofTask(session, showsClaimProgress ? (proofClaimId ?? null) : null, live, 10000);
  const mapAgents = useProjectCanvasActiveAgents(session, section === "workbench");
  const mapAgentItems = Array.isArray(mapAgents.data?.agents) ? mapAgents.data.agents : undefined;
  const claimProgress = useMemo(
    () =>
      buildClaimProgress({
        claims: projectClaims.data?.claims,
        inbox: inbox.data?.items,
        jobs: team.data?.jobs,
        proofTask: proofTask.data,
        activeAgents: mapAgentItems,
      }),
    [projectClaims.data, inbox.data, team.data, proofTask.data, mapAgentItems],
  );
  const paletteOpen = palette?.session === session;
  const openPalette = useCallback(() => setPalette({ session, query: "" }), [session]);
  const clearProjectAction = useCallback(() => setProjectAction(null), []);

  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (event.isComposing || event.defaultPrevented) return;
      if (event.key === SHORTCUTS.sheet) {
        if (
          event.repeat ||
          event.altKey ||
          event.ctrlKey ||
          event.metaKey ||
          document.querySelector("dialog[open]") ||
          (event.target instanceof HTMLElement &&
            event.target.closest(
              "input, textarea, select, [contenteditable]:not([contenteditable=false]), [role=textbox]",
            ))
        )
          return;
        event.preventDefault();
        setShortcutSheetOpen(true);
        return;
      }
      if (
        event.key.toUpperCase() !== SHORTCUTS.paletteKey ||
        (!event.metaKey && !event.ctrlKey) ||
        event.altKey ||
        event.shiftKey
      )
        return;
      if (document.querySelector("dialog[open]") && !paletteOpen) return;
      event.preventDefault();
      if (!event.repeat && !paletteOpen) openPalette();
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [openPalette, paletteOpen]);
  const saveWorkbench = useCallback(
    (position: WorkbenchPosition) => {
      setLastWorkbench({ session, position });
    },
    [session],
  );
  const previousHead = useRef<{ session: string; workspace: string; cursor: string } | null>(null);
  useEffect(() => {
    if (!comprehensive || !workspaceId(workspace) || !workspaceEventCursor(head)) {
      previousHead.current = null;
      return;
    }
    const previous = previousHead.current;
    previousHead.current = { session, workspace, cursor: head };
    // When disconnected, use the inbox's committed cursor to notice other changed views.
    if (
      !live &&
      previous?.session === session &&
      previous.workspace === workspace &&
      BigInt(head) > BigInt(previous.cursor) &&
      (sessionConnection?.workspace !== workspace || BigInt(head) > BigInt(sessionConnection.cursor))
    ) {
      for (const queryKey of workspaceEventQueries([{ kind: "change", area: "workspace" }], session)) {
        if (queryKey[0] !== "inbox") refreshWorkspaceQuery(queries, queryKey);
      }
    }
  }, [session, workspace, head, comprehensive, live, sessionConnection, queries]);
  const open = (claimId: string, nodeId?: string, proof?: boolean) => {
    setFocus({ claimId, nodeId, proof, nonce: Date.now() });
    // #274: a proof opens at its own address, so Back returns to the page it was opened from.
    go("workbench", proof || nodeId ? workbenchSub({ claimId, nodeId }) : "");
  };
  const runProjectAction = (request: ProjectActionRequest) => {
    setProjectAction({ session, request });
    // Stay at the current workbench address: an action does not close the open proof.
    if (section !== "workbench") go("workbench");
  };
  const claimMetadata = useClaims(session, paletteOpen);
  const claimId = position?.claimId;
  const paletteResults = usePaletteResults({
    session,
    workspaceId: workspace ?? inbox.data?.review_identity?.workspace_id,
    claimId,
    query: paletteOpen ? palette.query : "",
    enabled: paletteOpen,
    conversations: conversations.data?.threads,
    conversationsPending: conversations.isPending,
    tasks: agentWorkList.data?.tasks,
    tasksPending: agentWorkList.isPending,
    reviewItems: inbox.data?.items,
    followups: inbox.data?.clarification_review?.followups,
    reviewsPending: inbox.isPending,
    t,
    open,
    go,
  });
  const actionGroup = {
    label: t("palette.actions"),
    options: [
      graphAction(t, "add-theorem", () => runProjectAction({ id: "add-theorem" })),
      graphAction(t, "add-idea", () => runProjectAction({ id: "add-idea" })),
      graphAction(t, "organize-research", () => runProjectAction({ id: "organize-research" })),
      ...(claimMetadata.data?.claim_codes
        ? [graphAction(t, "research-references", () => runProjectAction({ id: "research-references" }))]
        : []),
      ...(claimId
        ? [
            graphAction(t, "open-proof", () => open(claimId, undefined, true)),
            graphAction(t, "proof-task", () => runProjectAction({ id: "proof-task", claimId })),
          ]
        : []),
      graphAction(t, "start-chat", () => {
        if (section === "chat") go("chat", "new");
        else setChatRequest({ session, value: { newConversation: true } });
      }),
    ],
  };
  // #326: the Work panel and its side panel read one snapshot built here.
  const workAgents = new Map(activityAgents.data?.agents?.map((agent) => [agent.id, agent]));
  const workClaimList = workClaims.data?.claims ?? [];
  // A filtered board and the recent-claims response may both omit related claims.
  const readerClaims = useMemo(
    () =>
      new Map(
        [...(projectClaims.data?.claims ?? []), ...(workClaims.data?.claims ?? [])].map((claim) => [claim.id, claim]),
      ),
    [projectClaims.data, workClaims.data],
  );
  const atlasById = new Map((atlas.data?.claims ?? []).map((claim) => [claim.id, claim]));
  const blockedByClaim = new Map([...atlasById].map(([id, claim]) => [id, claim.blocked ?? 0]));
  const setPeek = useCallback(
    (target: PeekTarget | null) => {
      if (target && !peek)
        peekOrigin.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      setPeekState(target ? { session, target, route } : null);
      if (!target && peek) {
        const origin = peekOrigin.current;
        requestAnimationFrame(() => {
          const fallback = document.querySelector<HTMLElement>(".section-main");
          (origin?.isConnected && origin !== document.body ? origin : fallback)?.focus({ preventScroll: true });
        });
      }
    },
    [peek, route, session],
  );
  // The shell handles Escape even before the lazy reading area or waiting item has loaded.
  useEffect(() => {
    if (!peek) return;
    const onEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || !canNavigateWork(event)) return;
      event.preventDefault();
      setPeek(null);
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [peek, setPeek]);
  // #345: one list of waiting items; the rail badge, Needs you and its filters all count it.
  const waiting = waitingItems(activity.rows);
  const filterKind = waitingFilter?.session === session ? waitingFilter.kind : null;
  const shownKind = filterKind && waiting.some((item) => item.kind === filterKind) ? filterKind : null;
  const work: WorkContextValue = {
    agents: workAgents,
    waiting,
    waitingStatus: waitingReadStatus(inbox, team, agentWorkList, agentWorkList.data?.available),
    waitingFilter: shownKind,
    setWaitingFilter: (kind) => setWaitingFilter(kind ? { session, kind } : null),
    shown: shownWaiting(waiting, shownKind),
    views: CLAIM_VIEWS.map((key) => ({
      key,
      href: destinationHref("claims", key === "all" ? "" : key),
      count: workClaimList.filter((claim) =>
        inClaimView(key, claim.id, {
          blocked: blockedByClaim,
          running: activity.runningByClaim,
          progress: claimProgress,
        }),
      ).length,
    })),
    pinned: pinnedRecords.map((entry) => {
      if (entry.kind === "claim") {
        const claim = readerClaims.get(entry.id);
        const inWaiting = waiting.some((item) => item.claimId === entry.id);
        if (!claim) {
          return {
            kind: "claim",
            id: entry.id,
            title: entry.label ?? null,
            status: "unknown",
            missing: true,
            inWaiting: false,
          };
        }
        return {
          kind: "claim",
          id: entry.id,
          title: claim.title,
          code: claimCode(claim),
          status: claim.status,
          missing: false,
          inWaiting,
        };
      }
      const task = agentWorkList.data?.tasks?.find((candidate) => candidate.id === entry.id);
      const inWaiting = waiting.some((item) => item.row.source === "work" && item.row.task.id === entry.id);
      const href = destinationHref("agent-work", entry.id);
      if (!task) {
        return {
          kind: "task",
          id: entry.id,
          title: entry.label ?? null,
          status: "unknown",
          missing: true,
          inWaiting: false,
          href,
        };
      }
      return {
        kind: "task",
        id: entry.id,
        title: task.title,
        status: task.status,
        missing: false,
        inWaiting,
        href,
      };
    }),
    isPinned: (id) => pinnedRecords.some((entry) => pinKey(entry.kind, entry.id) === pinKey("claim", id)),
    togglePin: (id, label) => toggleRecordPin("claim", id, label),
    isRecordPinned: (kind, id) => pinnedRecords.some((entry) => pinKey(entry.kind, entry.id) === pinKey(kind, id)),
    toggleRecordPin,
    peek,
    setPeek,
    renderPeek: () => (
      <Suspense fallback={null}>
        <WorkPeek
          key={peek?.kind === "claim" ? "claims" : "waiting"}
          session={session}
          claims={readerClaims}
          atlas={atlasById}
          progress={claimProgress}
          activity={activity.rows}
          proofTask={proofTask.isError ? undefined : proofTask.data}
          onAsk={(anchor) => setChatRequest({ session, value: anchor })}
          onNewProof={(claimId) => runProjectAction({ id: "proof-task", claimId })}
          tasks={agentWorkList.data?.tasks ?? []}
          reviewWorkspace={inbox.data?.review_identity?.workspace_id}
          signer={inbox.data?.review_identity?.display_name || undefined}
          clarificationWorkspace={inbox.data?.clarification_review?.workspace_id}
          onOpen={(claimId, nodeId) => open(claimId, nodeId, true)}
        />
      </Suspense>
    ),
  };

  return (
    <LiveWorkspaceUpdates.Provider value={live}>
      <ConversationEditors key={session} session={session}>
        <div className="workbench-frame">
          <div className="shell">
            {eventFeed && (
              <WorkspaceEventFeed
                key={`${session}:${eventFeed.workspace_id}:${comprehensive}`}
                session={session}
                workspace={eventFeed.workspace_id}
                bootstrapCursor={eventFeed.cursor}
                comprehensive={comprehensive}
                onConnection={setConnection}
              />
            )}
            <Rail
              current={section}
              badges={{
                team: { count: activity.counts.running, live: true },
                work: { count: waiting.length },
              }}
              onSearch={openPalette}
            />
            <WorkContext.Provider value={work}>
              {/* #345: records carry no counts of their own; what waits is counted once, in Needs you. */}
              <SpaceCounts.Provider value={{}}>
                <Suspense
                  fallback={
                    <div className="page-body" role="status">
                      {t("common.loading")}
                    </div>
                  }
                >
                  {isGallery ? (
                    <GalleryPage />
                  ) : section === "review" ? (
                    <ReviewPage session={session} sub={sub} onOpen={open} />
                  ) : section === "agent-work" && (sub === "results" || sub.startsWith("results/")) ? (
                    <WorkResultsPage session={session} sub={sub} workspace={workWorkspace} />
                  ) : section === "agent-work" ? (
                    <AgentWorkPage
                      session={session}
                      sub={sub}
                      proofRunCounts={activity.countsByKind.proofRuns}
                      onOpenClaim={open}
                      activity={
                        showsActivity && (
                          <WorkspaceActivityList
                            activity={activity}
                            agents={new Map(activityAgents.data?.agents.map((agent) => [agent.id, agent]))}
                            selectedFilter={activityFilter}
                            onFilter={setActivityFilter}
                            loading={activityLoading}
                            unavailable={activityUnavailable}
                            onOpenProof={(id, nodeId) => open(id, nodeId, true)}
                            onOpenThread={(thread) => go("chat", thread.id)}
                            triageWorkspace={pinScope}
                          />
                        )
                      }
                    />
                  ) : section === "claims" ? (
                    <ClaimsPage
                      session={session}
                      sub={sub}
                      onOpen={open}
                      claimProgress={claimProgress}
                      claimReviews={activity.reviewItemsByClaim}
                      atlasClaims={atlas.data?.claims}
                      running={activity.runningByClaim}
                      onNewClaim={() => runProjectAction({ id: "add-theorem" })}
                    />
                  ) : section === "learning" ? (
                    <LearningPage
                      session={session}
                      workspace={inbox.isError ? undefined : workWorkspace}
                      workspaceLoading={inbox.isPending}
                      sub={sub}
                    />
                  ) : section === "library" ? (
                    <LibraryPage session={session} sub={sub} onOpen={open} />
                  ) : section === "chat" ? (
                    <ConversationsPage
                      session={session}
                      sub={sub}
                      onOpen={open}
                      runningByProofNode={activity.runningByProofNode}
                      agentWork={{
                        tasks: agentWorkList.data?.tasks ?? [],
                        pending: agentWorkList.isPending,
                        unavailable: agentWorkList.isError || agentWorkList.data?.available === false,
                      }}
                    />
                  ) : section === "team" ? (
                    <TeamPage
                      session={session}
                      sub={sub}
                      onOpen={open}
                      runningJobs={activity.countsByKind.proofRuns.running}
                    />
                  ) : section === "progress" ? (
                    <ProgressPage
                      session={session}
                      sub={sub}
                      onOpen={open}
                      onProofTask={(claimId) => runProjectAction({ id: "proof-task", claimId })}
                    />
                  ) : section === "settings" ? (
                    <SettingsPage
                      session={session}
                      workspace={workWorkspace}
                      sub={sub}
                      onResetLayout={resetLayout}
                      onShowShortcuts={() => setShortcutSheetOpen(true)}
                      updates={releaseUpdates}
                    />
                  ) : section === "help" ? (
                    <HelpPage sub={sub} onShowShortcuts={() => setShortcutSheetOpen(true)} />
                  ) : (
                    <Workbench
                      workspace={workWorkspace}
                      key={session}
                      session={session}
                      claimProgress={claimProgress}
                      claimReviews={activity.reviewItemsByClaim}
                      focus={focus}
                      onFocusHandled={setFocus}
                      returnTo={position}
                      onPositionChange={saveWorkbench}
                      onChatAnchor={(anchor, title, starterScope) =>
                        setChatRequest({ session, value: { anchor, title, starterScope } })
                      }
                      onChatStarterScope={saveChatStarterScope}
                      actionRequest={projectAction?.session === session ? projectAction.request : undefined}
                      onActionHandled={clearProjectAction}
                      address={sub}
                      onAddress={setWorkbenchAddress}
                    />
                  )}
                </Suspense>
              </SpaceCounts.Provider>
            </WorkContext.Provider>
            <ReleaseUpdateNotice updates={releaseUpdates} />
          </div>
          <AgentChatDock
            session={session}
            route={route}
            request={chatRequest?.session === session ? chatRequest.value : null}
            starterScope={
              section === "workbench" && chatSelection?.session === session ? chatSelection.scope : undefined
            }
            activity={activity}
            activityLoading={activityLoading}
            activityUnavailable={activityUnavailable}
            conversations={conversations.data?.threads ?? []}
            conversationsLoading={conversations.isPending}
            onOpenProof={(id, nodeId) => open(id, nodeId, true)}
          />
          <CommandPalette
            open={paletteOpen}
            groups={
              paletteResults.scoped
                ? paletteResults.groups
                : paletteOpen && !palette.query.trim()
                  ? [...paletteResults.groups.slice(0, 1), actionGroup, ...paletteResults.groups.slice(1)]
                  : [...paletteResults.groups, actionGroup]
            }
            loading={paletteResults.isLoading}
            onClose={() => setPalette(null)}
            onQueryChange={(query) =>
              setPalette((current) => (current?.session === session ? { session, query } : current))
            }
          />
          <ShortcutSheet open={shortcutSheetOpen} onClose={() => setShortcutSheetOpen(false)} />
        </div>
      </ConversationEditors>
    </LiveWorkspaceUpdates.Provider>
  );
}
