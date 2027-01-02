import { useContext, useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { TeamAgent } from "../api/teamAgents";
import { currentEntry, currentRoute, entryHref, SPACES } from "../shell/spaces";
import { useWork, waitingKindCounts, type WaitingItem } from "../shell/workContext";
import {
  SAVED_VIEWS_EVENT,
  readHiddenBuiltinViews,
  readSavedViews,
  requestSavedView,
  writeHiddenBuiltinViews,
  type SavedView,
} from "../shell/savedViews";
import { Button } from "../ui/Button";
import { StatusMark } from "../ui/StatusMark";
import { errorText } from "../workbench/errorText";
import { Menu } from "./FloatingControls";
import { Chevron, WorkbenchIcon } from "./Icons";
import { SpaceCounts } from "./SectionLayout";
import { relativeTime, workspaceActivityDisplay } from "./WorkspaceActivity";
import "../styles/work-panel.css";

// #326: the Work panel — what waits for you, claim views, pinned claims and the record pages.

const WAITING_ROWS = 4;

export function WaitingStatus() {
  const { t } = useTranslation();
  const status = useWork()?.waitingStatus;
  if (!status) return null;
  const messages = new Set(
    status.failures.map(({ error, reason }) => errorText(t, error, `workPanel.reads.${reason}`)),
  );
  return (
    <div className="waiting-status">
      <div role="status">
        {messages.size === 0
          ? t("workPanel.reads.loading")
          : [...messages].map((message) => <p key={message}>{message}</p>)}
      </div>
      {messages.size > 0 && (
        <Button unstyled className="button" disabled={status.retrying} onClick={status.retry}>
          {t("workPanel.reads.retry")}
        </Button>
      )}
    </div>
  );
}

function WaitingRow({
  item,
  agents,
  index,
  now,
}: {
  item: WaitingItem;
  agents: ReadonlyMap<string, TeamAgent>;
  index: number;
  now: number;
}) {
  const { t, i18n } = useTranslation();
  const work = useWork()!;
  const { title: activityTitle, details, url } = workspaceActivityDisplay(t, agents, item.row);
  const at = item.row.time?.at;
  const kindLabel = t(`workPanel.kinds.${item.kind}`);
  // Activity distinguishes results on the same claim. Needs you puts the claim first.
  const claim = item.row.source === "review" && item.row.item.kind === "review_evidence" && item.row.item.claim_title;
  const title = claim || activityTitle;
  const detail = (claim ? [activityTitle] : details).find((entry) => entry && entry !== kindLabel && entry !== title);
  // A review detail already identifies the action or the exact result. Its mark names the kind.
  const meta = item.row.source === "review" ? detail || kindLabel : [kindLabel, detail].filter(Boolean).join(" · ");
  const open = work.peek?.kind === "waiting" && work.peek.id === item.id;
  const opensPage =
    item.row.source === "review" && (item.row.item.kind === "review_squad_run" || currentRoute().section === "review");
  const handle = () => {
    if (opensPage) {
      work.setPeek(null);
      window.location.hash = url;
    } else work.setPeek({ kind: "waiting", id: item.id, index });
  };
  return (
    <li className="waiting-row" data-open={open}>
      <Button unstyled className="waiting-main" aria-haspopup={opensPage ? undefined : "dialog"} onClick={handle}>
        <StatusMark
          className="waiting-mark"
          kind="waiting"
          value={item.kind}
          label={kindLabel}
          named={item.row.source === "review" && Boolean(detail)}
        />
        <span className="waiting-text">
          <strong className="math" title={title}>
            {title}
          </strong>
          <span className="waiting-meta">
            <small title={meta}>{meta}</small>
            {at && (
              <time dateTime={at} title={new Date(at).toLocaleString(i18n.language)}>
                {relativeTime(i18n.language, at, now)}
              </time>
            )}
          </span>
        </span>
      </Button>
      <span className="waiting-actions">
        <Button unstyled className="waiting-action primary" onClick={handle}>
          {t("workPanel.handle")}
        </Button>
        <a className="waiting-action" href={url}>
          {t("workPanel.openPage")}
        </a>
      </span>
    </li>
  );
}

const FOLDED_KEY = "trellin.work.panel.folded";

/** Panel sections folded by the researcher, kept on this device. */
function useFoldedSections() {
  const [folded, setFolded] = useState<ReadonlySet<string>>(() => {
    try {
      const saved = JSON.parse(window.localStorage.getItem(FOLDED_KEY) ?? "[]");
      return new Set(Array.isArray(saved) ? saved.filter((key): key is string => typeof key === "string") : []);
    } catch {
      return new Set();
    }
  });
  function toggle(key: string) {
    const next = new Set(folded);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    setFolded(next);
    try {
      window.localStorage.setItem(FOLDED_KEY, JSON.stringify([...next]));
    } catch {
      // Folding still applies to this window.
    }
  }
  return [folded, toggle] as const;
}

function SectionHead({
  id,
  label,
  open,
  onToggle,
  action,
}: {
  id: string;
  label: string;
  open: boolean;
  onToggle: () => void;
  action?: ReactNode;
}) {
  return (
    <div className="work-section-head">
      <Button
        unstyled
        className="work-section-toggle"
        aria-expanded={open}
        aria-controls={`work-section-${id}`}
        onClick={onToggle}
      >
        <Chevron />
        <span id={`work-section-${id}-title`}>{label}</span>
      </Button>
      {open && action}
    </div>
  );
}

const VIEW_ICONS: Record<string, string> = {
  all: "work",
  running: "running",
  blocked: "blocked",
  advance: "advance",
};
const RECORD_ICONS: Record<string, string> = {
  review: "review",
  "agent-tasks": "agent-work",
  library: "library",
};

/**
 * #326: the Work panel. Each section folds from its heading. A record page's own groups sit indented under its
 * entry, so moving between records changes only that entry's branch.
 */
export function WorkPanelSections({ pageGroups }: { pageGroups?: ReactNode }) {
  const { t } = useTranslation();
  const work = useWork();
  const spaceCounts = useContext(SpaceCounts);
  const [folded, toggle] = useFoldedSections();
  const [now, setNow] = useState(Date.now);
  const [hiddenBuiltin, setHiddenBuiltin] = useState<string[]>(readHiddenBuiltinViews);
  const [pinnedSaved, setPinnedSaved] = useState<{ section: "claims" | "agent-work"; view: SavedView<unknown> }[]>(
    () => [
      ...readSavedViews("claims")
        .filter((view) => view.pinned)
        .map((view) => ({ section: "claims" as const, view })),
      ...readSavedViews("agent-work")
        .filter((view) => view.pinned)
        .map((view) => ({ section: "agent-work" as const, view })),
    ],
  );
  useEffect(() => {
    const sync = () =>
      setPinnedSaved([
        ...readSavedViews("claims")
          .filter((view) => view.pinned)
          .map((view) => ({ section: "claims" as const, view })),
        ...readSavedViews("agent-work")
          .filter((view) => view.pinned)
          .map((view) => ({ section: "agent-work" as const, view })),
      ]);
    window.addEventListener(SAVED_VIEWS_EVENT, sync);
    return () => window.removeEventListener(SAVED_VIEWS_EVENT, sync);
  }, []);
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(tick);
  }, []);
  if (!work) return null;
  const kinds = waitingKindCounts(work.waiting);
  const route = currentRoute();
  const current = currentEntry(route)?.key;
  const records = SPACES.find((space) => space.id === "work")!.entries.filter((entry) => entry.key !== "claims");
  const viewCurrent = (target: string) =>
    route.section === "claims" && `#claims${route.sub ? "/" + route.sub : ""}` === target;
  const open = (key: string) => !folded.has(key);
  const branchKey = `records:${current}`;
  const currentIndex = records.findIndex((entry) => entry.key === current);
  const split = pageGroups && currentIndex >= 0 ? currentIndex + 1 : records.length;

  const currentRouteState = currentRoute();
  const activePinnedTask =
    currentRouteState.section === "agent-work" &&
    work.peek?.kind !== "waiting" &&
    work.pinned.some((item) => item.kind === "task" && item.id === currentRouteState.sub);
  const pinnedClaimIds = work.pinned.filter((item) => item.kind === "claim").map(({ id }) => id);
  const toggleBuiltinView = (key: string) => {
    const next = hiddenBuiltin.includes(key) ? hiddenBuiltin.filter((item) => item !== key) : [...hiddenBuiltin, key];
    setHiddenBuiltin(next);
    writeHiddenBuiltinViews(next);
  };
  const visibleBuiltinViews = work.views.filter((view) => !hiddenBuiltin.includes(view.key));

  const record = (entry: (typeof records)[number]) => {
    const count = spaceCounts[entry.key];
    const hasBranch = Boolean(pageGroups) && entry.key === current;
    const isCurrentRecord = entry.key === current && !(entry.key === "agent-tasks" && activePinnedTask);
    return (
      <div key={entry.key} className="work-record">
        <a className="nav-item" href={entryHref(entry)} aria-current={isCurrentRecord ? "page" : undefined}>
          <span className="nav-line">
            <WorkbenchIcon name={RECORD_ICONS[entry.key] ?? "details"} />
            <span className="label">{t(entry.labelKey)}</span>
            {count ? <span className="count">{count}</span> : null}
          </span>
        </a>
        {hasBranch && (
          <Button
            unstyled
            className="work-branch-toggle"
            aria-expanded={open(branchKey)}
            aria-label={t(open(branchKey) ? "workPanel.foldGroups" : "workPanel.unfoldGroups", {
              name: t(entry.labelKey),
            })}
            onClick={() => toggle(branchKey)}
          >
            <Chevron />
          </Button>
        )}
      </div>
    );
  };

  return (
    <>
      <section className="nav-group work-waiting" aria-labelledby="work-section-waiting-title">
        <SectionHead
          id="waiting"
          label={
            work.waitingStatus
              ? work.waiting.length
                ? t("workPanel.reads.partial", { count: work.waiting.length })
                : t("workPanel.waitingLabel")
              : t("workPanel.waiting", { count: work.waiting.length })
          }
          open={open("waiting")}
          onToggle={() => toggle("waiting")}
          action={
            work.shown.length > 0 && (
              <Button
                unstyled
                className="work-section-link"
                onClick={() => work.setPeek({ kind: "waiting", id: work.shown[0]!.id, index: 0 })}
              >
                {t("workPanel.handleAll")}
              </Button>
            )
          }
        />
        {open("waiting") && (
          <div id="work-section-waiting">
            <WaitingStatus />
            {kinds.length > 1 && (
              <div className="work-waiting-filter" role="group" aria-label={t("workPanel.filterLabel")}>
                <Button unstyled aria-pressed={work.waitingFilter === null} onClick={() => work.setWaitingFilter(null)}>
                  {t("workPanel.filterAll", { count: work.waiting.length })}
                </Button>
                {kinds.map(({ kind, count }) => (
                  <Button
                    key={kind}
                    unstyled
                    aria-pressed={work.waitingFilter === kind}
                    onClick={() => work.setWaitingFilter(work.waitingFilter === kind ? null : kind)}
                  >
                    {t(`workPanel.filterKinds.${kind}`, { count })}
                  </Button>
                ))}
              </div>
            )}
            {work.shown.length ? (
              <ul role="list">
                {work.shown.slice(0, WAITING_ROWS).map((item, index) => (
                  <WaitingRow key={item.id} item={item} agents={work.agents} index={index} now={now} />
                ))}
              </ul>
            ) : (
              !work.waitingStatus && <p className="nav-empty">{t("workPanel.nothingWaiting")}</p>
            )}
            {work.shown.length > WAITING_ROWS && (
              // #345: the rest open in the floating window, from the first one not listed.
              <Button
                unstyled
                className="work-more"
                onClick={() => work.setPeek({ kind: "waiting", id: work.shown[WAITING_ROWS]!.id, index: WAITING_ROWS })}
              >
                {t("workPanel.more", { count: work.shown.length - WAITING_ROWS })}
              </Button>
            )}
          </div>
        )}
      </section>

      <div className="nav-group work-views">
        <SectionHead
          id="views"
          label={t("workPanel.views")}
          open={open("views")}
          onToggle={() => toggle("views")}
          action={
            <Menu
              label={t("savedViews.manageBuiltin")}
              triggerClassName="work-section-link"
              trigger={t("savedViews.customize")}
              placement="bottom-end"
              groups={[
                {
                  label: t("savedViews.builtinViews"),
                  multiple: true,
                  options: work.views.map((view) => ({
                    id: `builtin:${view.key}`,
                    label: t(`claimsPage.filter.${view.key}`),
                    current: !hiddenBuiltin.includes(view.key),
                    onSelect: () => toggleBuiltinView(view.key),
                  })),
                },
                ...(hiddenBuiltin.length
                  ? [
                      {
                        options: [
                          {
                            id: "show-all-builtin",
                            label: t("savedViews.showAll"),
                            onSelect: () => {
                              setHiddenBuiltin([]);
                              writeHiddenBuiltinViews([]);
                            },
                          },
                        ],
                      },
                    ]
                  : []),
              ]}
            />
          }
        />
        {open("views") && (
          <div id="work-section-views">
            {visibleBuiltinViews.map((view) => (
              <a
                key={view.key}
                className="nav-item"
                href={view.href}
                aria-current={viewCurrent(view.href) ? "page" : undefined}
              >
                <span className="nav-line">
                  <WorkbenchIcon name={VIEW_ICONS[view.key] ?? "work"} />
                  <span className="label">{t(`claimsPage.filter.${view.key}`)}</span>
                  <span className="count">{view.count}</span>
                </span>
              </a>
            ))}
            {pinnedSaved.map(({ section, view }) => (
              <a
                key={`saved:${section}:${view.id}`}
                className="nav-item work-saved-view-link"
                href={section === "claims" ? "#claims" : "#agent-work"}
                onClick={() => requestSavedView(section, view.id)}
              >
                <span className="nav-line">
                  <WorkbenchIcon name="pin" />
                  <span className="label">{view.name}</span>
                </span>
              </a>
            ))}
          </div>
        )}
      </div>

      {work.pinned.length > 0 && (
        <div className="nav-group work-pins">
          <SectionHead id="pins" label={t("workPanel.pinned")} open={open("pins")} onToggle={() => toggle("pins")} />
          {open("pins") && (
            <div id="work-section-pins">
              {work.pinned.map((item) => {
                const label = item.title || (item.missing ? t("workPanel.unavailable") : t("sidebar.untitled"));
                const isCurrent =
                  item.kind === "claim"
                    ? work.peek?.kind === "claim" && work.peek.id === item.id
                    : route.section === "agent-work" && route.sub === item.id && work.peek?.kind !== "waiting";
                const statusKind = item.missing ? "issue" : item.kind;
                const statusValue = item.missing ? "unavailable" : item.status;
                return (
                  <div
                    key={`${item.kind}:${item.id}`}
                    className="work-pin-row"
                    data-missing={item.missing ? "true" : undefined}
                    data-open={isCurrent ? "true" : undefined}
                  >
                    {item.kind === "task" && item.href ? (
                      <a
                        className="nav-item work-pin"
                        href={item.href}
                        aria-current={isCurrent ? "page" : undefined}
                        title={item.inWaiting ? `${label} · ${t("workPanel.inNeedsYou")}` : label}
                      >
                        <span className="nav-line">
                          <StatusMark className="work-pin-mark" kind={statusKind} value={statusValue} />
                          <span className="label">{label}</span>
                          {item.missing && <span className="work-pin-flag">{t("workPanel.unavailableShort")}</span>}
                          {!item.missing && item.inWaiting && (
                            <span className="work-pin-flag" title={t("workPanel.inNeedsYou")}>
                              {t("workPanel.inNeedsYou")}
                            </span>
                          )}
                        </span>
                      </a>
                    ) : (
                      <Button
                        unstyled
                        className="nav-item work-pin"
                        aria-current={isCurrent ? "true" : undefined}
                        title={item.inWaiting ? `${label} · ${t("workPanel.inNeedsYou")}` : label}
                        onClick={() => work.setPeek({ kind: "claim", id: item.id, order: pinnedClaimIds })}
                      >
                        <span className="nav-line">
                          <StatusMark className="work-pin-mark" kind={statusKind} value={statusValue} />
                          {item.code && <span className="work-pin-code">{item.code}</span>}
                          <span className="label">{label}</span>
                          {item.missing && <span className="work-pin-flag">{t("workPanel.unavailableShort")}</span>}
                          {!item.missing && item.inWaiting && (
                            <span className="work-pin-flag" title={t("workPanel.inNeedsYou")}>
                              {t("workPanel.inNeedsYou")}
                            </span>
                          )}
                        </span>
                      </Button>
                    )}
                    <Button
                      unstyled
                      className="work-pin-remove"
                      aria-label={t("workPanel.unpinItem", { title: label })}
                      title={t("workPeek.unpin")}
                      onClick={() => work.toggleRecordPin(item.kind, item.id, item.title)}
                    >
                      {"×"}
                    </Button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      <div className="nav-group space-entries work-records">
        <SectionHead
          id="records"
          label={t("workPanel.records")}
          open={open("records")}
          onToggle={() => toggle("records")}
        />
        {open("records") && <div id="work-section-records">{records.slice(0, split).map(record)}</div>}
      </div>
      {open("records") && pageGroups && open(branchKey) && <div className="work-branch">{pageGroups}</div>}
      {open("records") && split < records.length && (
        <div className="nav-group space-entries work-records-rest">{records.slice(split).map(record)}</div>
      )}
    </>
  );
}
