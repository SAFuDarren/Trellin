import { useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { summarizeBatchOutcomes, type BatchAction, type BatchRunResult } from "../shell/batchActions";
import { Button } from "../ui/Button";
import { ContextMenu } from "../ui/Menu";
import type { ContextMenuAnchor, FloatingGroup } from "../ui/floating";

export function useWorkItemSelection(scope: string, ids: readonly string[]) {
  const [state, setState] = useState<{ scope: string; selected: ReadonlySet<string>; anchor?: string }>(() => ({
    scope,
    selected: new Set(),
  }));
  if (state.scope !== scope) setState({ scope, selected: new Set() });

  const selected = ids.filter((id) => state.scope === scope && state.selected.has(id));
  const selectedIds = new Set(selected);
  function toggle(id: string, range: boolean) {
    const start = state.anchor ? ids.indexOf(state.anchor) : -1;
    const end = ids.indexOf(id);
    if (end < 0) return;
    if (range && start >= 0) {
      for (const member of ids.slice(Math.min(start, end), Math.max(start, end) + 1)) selectedIds.add(member);
      setState({ scope, selected: selectedIds, anchor: state.anchor });
    } else {
      if (!selectedIds.delete(id)) selectedIds.add(id);
      setState({ scope, selected: selectedIds, anchor: id });
    }
  }

  return {
    selected,
    contains: (id: string) => state.scope === scope && state.selected.has(id),
    toggle,
    clear: () => setState({ scope, selected: new Set() }),
    selectAll: () => setState({ scope, selected: new Set(ids), anchor: state.anchor ?? ids[0] }),
  };
}

type Selection = ReturnType<typeof useWorkItemSelection>;

export function WorkSelectionCheckbox({ id, title, selection }: { id: string; title: string; selection: Selection }) {
  const { t } = useTranslation();
  return (
    <input
      className="work-selection-checkbox"
      type="checkbox"
      checked={selection.contains(id)}
      aria-label={t("workSelection.select", { title })}
      onChange={(event) => selection.toggle(id, event.nativeEvent instanceof MouseEvent && event.nativeEvent.shiftKey)}
    />
  );
}

export function WorkSelectionArea({
  label,
  selection,
  linkForId,
  batchActions,
  children,
}: {
  label: string;
  selection: Selection;
  linkForId?: (id: string) => string;
  batchActions?: readonly BatchAction[];
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const [copyResult, setCopyResult] = useState<{
    references: string;
    status: "copied" | "copyFailed" | "linksCopied";
  }>();
  const [batchResult, setBatchResult] = useState<BatchRunResult | null>(null);
  const [runningBatch, setRunningBatch] = useState(false);
  const [contextAnchor, setContextAnchor] = useState<ContextMenuAnchor | null>(null);
  const areaRef = useRef<HTMLDivElement>(null);
  const copyButtonRef = useRef<HTMLButtonElement>(null);
  const references = selection.selected.join("\n");
  const count = selection.selected.length;

  function clear() {
    selection.clear();
    setCopyResult(undefined);
    setContextAnchor(null);
  }

  async function runAction(action: BatchAction, targetIds: readonly string[]) {
    if (!targetIds.length || runningBatch) return;
    setRunningBatch(true);
    setCopyResult(undefined);
    try {
      const { outcomes, undo } = await action.execute(targetIds);
      setBatchResult(summarizeBatchOutcomes(action.id, action.label, outcomes, undo));
    } finally {
      setRunningBatch(false);
    }
  }

  async function copy(kind: "ids" | "links") {
    setCopyResult(undefined);
    const text = kind === "links" && linkForId ? selection.selected.map((id) => linkForId(id)).join("\n") : references;
    try {
      await navigator.clipboard.writeText(text);
      setCopyResult({ references: text, status: kind === "links" ? "linksCopied" : "copied" });
    } catch {
      setCopyResult({ references: text, status: "copyFailed" });
    }
  }

  function openContextMenu(event: MouseEvent<HTMLDivElement>) {
    if (count === 0) return;
    const anchorEl = copyButtonRef.current ?? (event.currentTarget as unknown as HTMLButtonElement);
    event.preventDefault();
    setContextAnchor({ element: anchorEl, point: { x: event.clientX, y: event.clientY } });
  }

  function shortcut(event: KeyboardEvent<HTMLDivElement>) {
    if (event.defaultPrevented || event.nativeEvent.isComposing || event.altKey) return;
    const target = event.target;
    if (
      !(target instanceof Element) ||
      target.closest("textarea, select, input:not([type='checkbox']), [contenteditable]")
    )
      return;
    if (event.key === "Escape" && count) {
      event.preventDefault();
      if (target.closest(".work-selection-actions")) event.currentTarget.focus();
      clear();
    } else if (event.key.toLowerCase() === "a" && (event.ctrlKey || event.metaKey) && !event.shiftKey) {
      event.preventDefault();
      setCopyResult(undefined);
      selection.selectAll();
    } else if (
      count > 0 &&
      (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) &&
      copyButtonRef.current
    ) {
      event.preventDefault();
      setContextAnchor({ element: copyButtonRef.current });
    }
  }

  const contextGroups: FloatingGroup[] = [
    {
      label: t("workSelection.actions"),
      options: [
        ...(batchActions ?? []).map((action) => ({
          id: action.id,
          label: action.label,
          destructive: action.destructive,
          onSelect: () => void runAction(action, selection.selected),
        })),
        {
          id: "copy-ids",
          label: t("workSelection.copy"),
          onSelect: () => void copy("ids"),
        },
        ...(linkForId
          ? [
              {
                id: "open-in-new-tab",
                label: t("tabs.openInNewTab"),
                onSelect: () => {
                  for (const id of selection.selected) {
                    const target = linkForId(id);
                    if (target) {
                      window.dispatchEvent(new CustomEvent("trellin:open-tab", { detail: { hash: target } }));
                    }
                  }
                },
              },
              {
                id: "copy-links",
                label: t("workSelection.copyLinks"),
                onSelect: () => void copy("links"),
              },
            ]
          : []),
        {
          id: "clear",
          label: t("workSelection.clear"),
          onSelect: () => {
            areaRef.current?.focus();
            clear();
          },
        },
      ],
    },
  ];

  const retryAction = batchResult?.failedIds.length
    ? batchActions?.find((action) => action.id === batchResult.actionId)
    : undefined;

  return (
    <div
      ref={areaRef}
      className="work-selection-area"
      role="region"
      aria-label={t("workSelection.region", { label })}
      tabIndex={0}
      onKeyDown={shortcut}
      onContextMenu={openContextMenu}
    >
      {children}
      {/* After the list and floating at its bottom edge, so selecting never moves a row (#272, #283). */}
      {(count > 0 || batchResult) && (
        <div className="work-selection-actions" role="group" aria-label={t("workSelection.actions")}>
          {count > 0 && (
            <>
              <span role="status">{t("workSelection.count", { count })}</span>
              {batchActions?.map((action) => (
                <Button
                  key={action.id}
                  unstyled
                  className="button"
                  disabled={runningBatch}
                  onClick={() => void runAction(action, selection.selected)}
                >
                  {action.label}
                </Button>
              ))}
              <Button unstyled ref={copyButtonRef} className="button" onClick={() => void copy("ids")}>
                {t("workSelection.copy")}
              </Button>
              {linkForId && (
                <Button unstyled className="button" onClick={() => void copy("links")}>
                  {t("workSelection.copyLinks")}
                </Button>
              )}
              <Button
                unstyled
                className="button"
                onClick={(event) => {
                  event.currentTarget.closest<HTMLElement>(".work-selection-area")?.focus();
                  clear();
                }}
              >
                {t("workSelection.clear")}
              </Button>
            </>
          )}
          <span className="work-selection-notice" role="status">
            {copyResult?.references === references && copyResult.status !== "linksCopied"
              ? t(`workSelection.${copyResult.status}`)
              : copyResult?.status === "linksCopied"
                ? t("workSelection.linksCopied")
                : batchResult
                  ? t("workSelection.outcome", {
                      action: batchResult.actionLabel,
                      succeeded: batchResult.succeeded,
                      failed: batchResult.failed,
                    })
                  : ""}
          </span>
          {batchResult?.undo && (
            <Button
              variant="ghost"
              size="compact"
              onClick={() => {
                batchResult.undo?.();
                setBatchResult(null);
              }}
            >
              {t("workSelection.undo")}
            </Button>
          )}
          {retryAction && batchResult && (
            <Button
              variant="ghost"
              size="compact"
              disabled={runningBatch}
              onClick={() => void runAction(retryAction, batchResult.failedIds)}
            >
              {t("workSelection.retryFailed", { count: batchResult.failedIds.length })}
            </Button>
          )}
          {count === 0 && batchResult && (
            <Button variant="ghost" size="compact" onClick={() => setBatchResult(null)}>
              {t("workSelection.dismiss")}
            </Button>
          )}
        </div>
      )}
      {contextAnchor && count > 0 && (
        <ContextMenu
          anchor={contextAnchor}
          label={t("workSelection.actions")}
          groups={contextGroups}
          onDismiss={() => setContextAnchor(null)}
        />
      )}
    </div>
  );
}
