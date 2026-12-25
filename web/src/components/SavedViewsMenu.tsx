// SPDX-License-Identifier: Apache-2.0
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Field, Popover } from "../ui";
import {
  APPLY_SAVED_VIEW_EVENT,
  SAVED_VIEWS_EVENT,
  consumePendingSavedView,
  createSavedView,
  deleteSavedView,
  moveSavedView,
  readSavedViews,
  renameSavedView,
  togglePinSavedView,
  writeSavedViews,
  type SavedView,
  type SavedViewSection,
} from "../shell/savedViews";
import { WorkbenchIcon } from "./Icons";
import "../styles/work-display.css";

/**
 * Manages persisted named views for Claims or Agent work and applies views selected
 * from the sidebar Work panel (#247).
 */
export function useSavedViews<TState>(section: SavedViewSection, onApply: (state: TState) => void) {
  const [views, setViews] = useState<SavedView<TState>[]>(() => readSavedViews<TState>(section));

  function update(next: SavedView<TState>[]) {
    setViews(next);
    writeSavedViews(section, next);
  }

  useEffect(() => {
    const sync = () => setViews(readSavedViews<TState>(section));
    window.addEventListener(SAVED_VIEWS_EVENT, sync);
    return () => window.removeEventListener(SAVED_VIEWS_EVENT, sync);
  }, [section]);

  useEffect(() => {
    const applyById = (id: string) => {
      const match = readSavedViews<TState>(section).find((view) => view.id === id);
      if (match) onApply(match.state);
    };
    const pending = consumePendingSavedView(section);
    if (pending) applyById(pending);
    const listener = (event: Event) => {
      const detail = (event as CustomEvent<{ section: SavedViewSection; id: string }>).detail;
      if (detail?.section === section && detail.id) applyById(detail.id);
    };
    window.addEventListener(APPLY_SAVED_VIEW_EVENT, listener);
    return () => window.removeEventListener(APPLY_SAVED_VIEW_EVENT, listener);
  }, [section, onApply]);

  return {
    views,
    save: (name: string, state: TState) => update([...views, createSavedView(name, state)]),
    rename: (id: string, name: string) => update(renameSavedView(views, id, name)),
    togglePin: (id: string) => update(togglePinSavedView(views, id)),
    move: (id: string, direction: -1 | 1) => update(moveSavedView(views, id, direction)),
    remove: (id: string) => update(deleteSavedView(views, id)),
  };
}

export function SavedViewsMenu<TState>({
  views,
  currentState,
  onSave,
  onApply,
  onRename,
  onTogglePin,
  onMove,
  onDelete,
}: {
  views: SavedView<TState>[];
  currentState: TState;
  onSave: (name: string, state: TState) => void;
  onApply: (state: TState) => void;
  onRename: (id: string, name: string) => void;
  onTogglePin: (id: string) => void;
  onMove: (id: string, direction: -1 | 1) => void;
  onDelete: (id: string) => void;
}) {
  const { t } = useTranslation();
  const panelId = useId();
  const [name, setName] = useState("");
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");

  function submitSave() {
    if (!name.trim()) return;
    onSave(name, currentState);
    setName("");
  }

  return (
    <Popover
      label={t("savedViews.label")}
      panelId={panelId}
      popup="dialog"
      placement="bottom-end"
      triggerClassName="button board-control"
      trigger={
        <>
          <WorkbenchIcon name="pin" />
          {t("savedViews.label")}
        </>
      }
      className="saved-views-popover"
    >
      {(dismiss) => (
        <div className="saved-views-body">
          <form
            className="saved-views-create"
            onSubmit={(event) => {
              event.preventDefault();
              submitSave();
            }}
          >
            <Field label={t("savedViews.nameLabel")}>
              {(props) => (
                <input
                  {...props}
                  type="text"
                  value={name}
                  placeholder={t("savedViews.namePlaceholder")}
                  onChange={(event) => setName(event.target.value)}
                />
              )}
            </Field>
            <Button variant="primary" size="compact" type="submit" disabled={!name.trim()}>
              {t("savedViews.save")}
            </Button>
          </form>

          {views.length === 0 ? (
            <p className="saved-views-empty">{t("savedViews.empty")}</p>
          ) : (
            <ul className="saved-views-list" role="list" aria-label={t("savedViews.listLabel")}>
              {views.map((view, index) => (
                <li key={view.id} className="saved-view-row">
                  {renamingId === view.id ? (
                    <form
                      className="saved-view-rename"
                      onSubmit={(event) => {
                        event.preventDefault();
                        if (renameText.trim()) onRename(view.id, renameText);
                        setRenamingId(null);
                      }}
                    >
                      <input
                        type="text"
                        aria-label={t("savedViews.renameInput", { name: view.name })}
                        value={renameText}
                        autoFocus
                        onChange={(event) => setRenameText(event.target.value)}
                      />
                      <Button variant="primary" size="compact" type="submit">
                        {t("savedViews.done")}
                      </Button>
                    </form>
                  ) : (
                    <>
                      <Button
                        unstyled
                        className="saved-view-apply"
                        onClick={() => {
                          onApply(view.state);
                          dismiss();
                        }}
                      >
                        {view.name}
                      </Button>
                      <div className="saved-view-actions">
                        <Button
                          unstyled
                          className="saved-view-action"
                          aria-pressed={view.pinned}
                          aria-label={t(view.pinned ? "savedViews.unpin" : "savedViews.pin", { name: view.name })}
                          title={t(view.pinned ? "savedViews.unpinShort" : "savedViews.pinShort")}
                          onClick={() => onTogglePin(view.id)}
                        >
                          {view.pinned ? t("savedViews.pinnedMark") : t("savedViews.pinShort")}
                        </Button>
                        <Button
                          unstyled
                          className="saved-view-action"
                          aria-label={t("savedViews.rename", { name: view.name })}
                          onClick={() => {
                            setRenamingId(view.id);
                            setRenameText(view.name);
                          }}
                        >
                          {t("savedViews.renameShort")}
                        </Button>
                        <Button
                          unstyled
                          className="saved-view-action"
                          disabled={index === 0}
                          aria-label={t("savedViews.moveUp", { name: view.name })}
                          onClick={() => onMove(view.id, -1)}
                        >
                          {"↑"}
                        </Button>
                        <Button
                          unstyled
                          className="saved-view-action"
                          disabled={index === views.length - 1}
                          aria-label={t("savedViews.moveDown", { name: view.name })}
                          onClick={() => onMove(view.id, 1)}
                        >
                          {"↓"}
                        </Button>
                        <Button
                          unstyled
                          className="saved-view-action"
                          aria-label={t("savedViews.delete", { name: view.name })}
                          onClick={() => onDelete(view.id)}
                        >
                          {"×"}
                        </Button>
                      </div>
                    </>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Popover>
  );
}
