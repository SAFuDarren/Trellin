import { Button } from "../ui/Button";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  saveProjectSourceMode,
  sourceModeKey,
  sourceWorkspaceKey,
  updateWritebackConsent,
  useSourceWorkspace,
  useWritebackConsent,
  writebackConsentKey,
  type SourceMode,
  type SourceWorkspaceSummary,
  type WritebackConsent,
} from "../api/squadRuns";
import { desktopProjectLibrary } from "../workbench/desktop";
import "./source-workspace-bar.css";

function ComputerIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <rect x="3" y="4" width="18" height="12" rx="2" />
      <path d="M2 20h20" />
    </svg>
  );
}

function FolderIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
    </svg>
  );
}

function ChevronDownIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="m6 9 6 6 6-6" />
    </svg>
  );
}

/**
 * Compact folder + working-mode bar: shows local runtime, bound folder (switchable in the desktop app),
 * Worktree / Isolated copy toggle (unchecked = Direct folder mode), and project writeback consent.
 */
export function SourceWorkspaceBar({
  session,
  workspace,
  inline = false,
}: {
  session?: string;
  workspace?: string;
  inline?: boolean;
}) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const desktop = desktopProjectLibrary();
  const activeSession = session ?? "";
  const activeWorkspace = workspace ?? "";
  const queryEnabled = Boolean(activeSession && activeWorkspace);
  const summary = useSourceWorkspace(activeSession, activeWorkspace, queryEnabled);
  const consent = useWritebackConsent(activeSession, activeWorkspace, queryEnabled && Boolean(summary.data?.bound));
  const [optimisticMode, setOptimisticMode] = useState<SourceMode>();
  const [optimisticWriteback, setOptimisticWriteback] = useState<boolean>();

  const saveMode = useMutation({
    mutationFn: (choice: { source_revision: string; source_mode: SourceMode }) =>
      saveProjectSourceMode(activeSession, choice),
    onSuccess: (saved) => {
      queries.setQueryData(sourceModeKey(activeSession, activeWorkspace), saved);
      queries.setQueryData<SourceWorkspaceSummary | null>(sourceWorkspaceKey(activeSession, activeWorkspace), (prev) =>
        prev ? { ...prev, source_mode: saved.source_mode, source_revision: saved.source_revision } : prev,
      );
    },
    onError: () => {
      void summary.refetch();
    },
    onSettled: () => {
      setOptimisticMode(undefined);
    },
    retry: false,
  });

  const saveConsent = useMutation({
    mutationFn: (update: { consented?: boolean; enabled?: boolean }) => updateWritebackConsent(activeSession, update),
    onSuccess: (saved) => {
      queries.setQueryData<WritebackConsent | null>(writebackConsentKey(activeSession, activeWorkspace), saved);
    },
    onError: () => {
      void consent.refetch();
    },
    onSettled: () => {
      setOptimisticWriteback(undefined);
    },
    retry: false,
  });

  const data = summary.data;
  const bound = Boolean(data?.bound && data.folder_name);
  if (!bound && !desktop) return null;

  const isolated = (optimisticMode ?? data?.source_mode ?? "isolated") === "isolated";
  const canToggleMode = Boolean(bound && data?.source_revision && data.status === "available");
  const modeHintKey = !isolated
    ? "sourceWorkspace.modeHint.direct"
    : data?.is_git
      ? "sourceWorkspace.modeHint.worktree"
      : "sourceWorkspace.modeHint.copy";
  const writebackEnabled = optimisticWriteback ?? Boolean(consent.data?.consented && consent.data?.enabled);

  return (
    <section
      className="source-workspace-bar"
      data-inline={inline ? "true" : undefined}
      aria-label={t("sourceWorkspace.label")}
    >
      <span className="source-workspace-chip">
        <ComputerIcon />
        <span>{t("sourceWorkspace.runtimeLocal")}</span>
      </span>

      {desktop ? (
        <Button
          unstyled
          type="button"
          className="source-workspace-folder"
          title={bound ? t("sourceWorkspace.switchFolder") : t("sourceWorkspace.chooseFolder")}
          onClick={() => void desktop.act({ action: "folder" })}
        >
          <FolderIcon />
          <span className="source-workspace-folder-name">
            {bound ? data!.folder_name : t("sourceWorkspace.chooseFolder")}
          </span>
          <ChevronDownIcon />
        </Button>
      ) : (
        <span className="source-workspace-folder">
          <FolderIcon />
          <span className="source-workspace-folder-name">{data!.folder_name}</span>
        </span>
      )}

      {canToggleMode && (
        <>
          <label className="source-workspace-toggle">
            <input
              type="checkbox"
              checked={isolated}
              disabled={saveMode.isPending}
              onChange={({ target }) => {
                if (!data?.source_revision) return;
                const nextMode: SourceMode = target.checked ? "isolated" : "direct";
                setOptimisticMode(nextMode);
                saveMode.mutate({
                  source_revision: data.source_revision,
                  source_mode: nextMode,
                });
              }}
            />
            <span>{t(data?.is_git ? "sourceWorkspace.worktree" : "sourceWorkspace.isolatedCopy")}</span>
          </label>
          <span className="source-workspace-hint" role="status">
            {t(modeHintKey)}
          </span>
        </>
      )}

      {bound && consent.data && (
        <label className="source-workspace-toggle">
          <input
            type="checkbox"
            checked={writebackEnabled}
            disabled={saveConsent.isPending}
            onChange={({ target }) => {
              if (!consent.data) return;
              setOptimisticWriteback(target.checked);
              saveConsent.mutate(consent.data.consented ? { enabled: target.checked } : { consented: target.checked });
            }}
          />
          <span>{t("sourceWorkspace.writebackToggle")}</span>
        </label>
      )}

      {(saveMode.isError || saveConsent.isError) && (
        <span className="source-workspace-error" role="alert">
          {t(saveMode.isError ? "sourceWorkspace.modeSaveFailed" : "sourceWorkspace.consentSaveFailed")}
        </span>
      )}
    </section>
  );
}
