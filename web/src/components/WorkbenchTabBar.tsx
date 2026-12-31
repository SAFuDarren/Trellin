import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "../ui/Button";
import type { WorkbenchTab } from "../shell/workbenchTabs";
import "../styles/workbench-tabs.css";

export function WorkbenchTabBar({
  tabs,
  activeId,
  canBack,
  canForward,
  onBack,
  onForward,
  onSelect,
  onClose,
  onTogglePin,
  onMove,
  onNewTab,
}: {
  tabs: readonly WorkbenchTab[];
  activeId: string;
  canBack: boolean;
  canForward: boolean;
  onBack: () => void;
  onForward: () => void;
  onSelect: (tabId: string) => void;
  onClose: (tabId: string) => void;
  onTogglePin: (tabId: string) => void;
  onMove: (fromId: string, toId: string) => void;
  onNewTab: () => void;
}) {
  const { t } = useTranslation();
  const [draggingId, setDraggingId] = useState<string | null>(null);

  return (
    <div className="workbench-tab-bar" role="navigation" aria-label={t("tabs.barLabel")}>
      <div className="workbench-tab-nav">
        <Button
          unstyled
          type="button"
          className="workbench-tab-icon-btn"
          disabled={!canBack}
          aria-label={t("tabs.back")}
          title={t("tabs.back")}
          onClick={onBack}
        >
          {"←"}
        </Button>
        <Button
          unstyled
          type="button"
          className="workbench-tab-icon-btn"
          disabled={!canForward}
          aria-label={t("tabs.forward")}
          title={t("tabs.forward")}
          onClick={onForward}
        >
          {"→"}
        </Button>
      </div>
      <div className="workbench-tab-list" role="tablist" aria-label={t("tabs.listLabel")}>
        {tabs.map((tab) => {
          const active = tab.id === activeId;
          return (
            <div
              key={tab.id}
              className="workbench-tab-item"
              data-active={active || undefined}
              data-pinned={tab.pinned || undefined}
              draggable
              onDragStart={() => setDraggingId(tab.id)}
              onDragOver={(event) => event.preventDefault()}
              onDrop={(event) => {
                event.preventDefault();
                if (draggingId && draggingId !== tab.id) onMove(draggingId, tab.id);
                setDraggingId(null);
              }}
              onDragEnd={() => setDraggingId(null)}
            >
              <Button
                unstyled
                type="button"
                role="tab"
                aria-selected={active}
                className="workbench-tab-select"
                title={tab.title}
                onClick={() => onSelect(tab.id)}
              >
                {tab.pinned && (
                  <span className="workbench-tab-pin-mark" aria-hidden="true">
                    {"★"}
                  </span>
                )}
                <span className="workbench-tab-label">{tab.title}</span>
              </Button>
              <Button
                unstyled
                type="button"
                className="workbench-tab-icon-btn"
                aria-label={t(tab.pinned ? "tabs.unpinNamed" : "tabs.pinNamed", { title: tab.title })}
                title={t(tab.pinned ? "tabs.unpin" : "tabs.pin")}
                onClick={() => onTogglePin(tab.id)}
              >
                {tab.pinned ? "★" : "☆"}
              </Button>
              {tabs.length > 1 && (
                <Button
                  unstyled
                  type="button"
                  className="workbench-tab-icon-btn"
                  aria-label={t("tabs.closeNamed", { title: tab.title })}
                  title={t("tabs.close")}
                  onClick={() => onClose(tab.id)}
                >
                  {"×"}
                </Button>
              )}
            </div>
          );
        })}
        <Button
          unstyled
          type="button"
          className="workbench-tab-icon-btn"
          aria-label={t("tabs.newTab")}
          title={t("tabs.newTab")}
          onClick={onNewTab}
        >
          {"+"}
        </Button>
      </div>
    </div>
  );
}
