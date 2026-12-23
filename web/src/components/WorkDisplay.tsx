import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { StatusMark } from "../ui/StatusMark";
import { Menu, type FloatingGroup } from "./FloatingControls";
import { Chevron, WorkbenchIcon } from "./Icons";
import "../styles/work-display.css";

const layouts = ["board", "list", "table"] as const;
export type WorkLayout = (typeof layouts)[number];

export const WORK_SORTS = ["updated", "created", "title"] as const;
export type WorkSort = (typeof WORK_SORTS)[number];

export const WORK_GROUPS = ["none", "status", "agent", "mode"] as const;
export type WorkGroup = (typeof WORK_GROUPS)[number];

export type WorkDisplayOptions = { sort: WorkSort; group: WorkGroup };
const DEFAULT_WORK_OPTIONS: WorkDisplayOptions = { sort: "updated", group: "none" };

const layoutIcons: Record<WorkLayout, string> = { board: "claims", list: "list", table: "table" };

export function useWorkLayout(section: "claims" | "agent-work", defaultLayout: WorkLayout) {
  const key = `trellin.work-display.${section}`;
  const [layout, setLayout] = useState(() => {
    try {
      const saved = window.localStorage.getItem(key);
      return layouts.find((layout) => layout === saved) ?? defaultLayout;
    } catch {
      return defaultLayout;
    }
  });
  function change(layout: WorkLayout) {
    setLayout(layout);
    try {
      window.localStorage.setItem(key, layout);
    } catch {
      // The menu still works when preference storage is unavailable.
    }
  }
  return [layout, change] as const;
}

export function useWorkDisplayOptions(section: "claims" | "agent-work") {
  const key = `trellin.work-display.${section}.options`;
  const [options, setOptions] = useState<WorkDisplayOptions>(() => {
    try {
      const saved = JSON.parse(window.localStorage.getItem(key) ?? "{}") as Partial<WorkDisplayOptions>;
      return {
        sort: WORK_SORTS.find((value) => value === saved.sort) ?? DEFAULT_WORK_OPTIONS.sort,
        group: WORK_GROUPS.find((value) => value === saved.group) ?? DEFAULT_WORK_OPTIONS.group,
      };
    } catch {
      return DEFAULT_WORK_OPTIONS;
    }
  });
  function change(next: WorkDisplayOptions) {
    setOptions(next);
    try {
      window.localStorage.setItem(key, JSON.stringify(next));
    } catch {
      // The menu still works when preference storage is unavailable.
    }
  }
  return [options, change] as const;
}

export function WorkDisplayMenu({
  layout,
  onChange,
  options,
  onOptionsChange,
}: {
  layout: WorkLayout;
  onChange: (layout: WorkLayout) => void;
  options?: WorkDisplayOptions;
  onOptionsChange?: (options: WorkDisplayOptions) => void;
}) {
  const { t } = useTranslation();
  const groups: FloatingGroup[] = [
    {
      label: t("workDisplay.layout"),
      options: layouts.map((value) => ({
        id: value,
        label: t(`workDisplay.${value}`),
        icon: <WorkbenchIcon name={layoutIcons[value]} />,
        current: value === layout,
        onSelect: () => onChange(value),
      })),
    },
    ...(options && onOptionsChange
      ? [
          {
            label: t("workDisplay.groupBy"),
            options: WORK_GROUPS.map((group) => ({
              id: `group:${group}`,
              label: t(`workDisplay.groups.${group}`),
              current: options.group === group,
              onSelect: () => onOptionsChange({ ...options, group }),
            })),
          },
          {
            label: t("workDisplay.sortBy"),
            options: WORK_SORTS.map((sort) => ({
              id: `sort:${sort}`,
              label: t(`workDisplay.sorts.${sort}`),
              current: options.sort === sort,
              onSelect: () => onOptionsChange({ ...options, sort }),
            })),
          },
        ]
      : []),
  ];
  return (
    <Menu
      label={t("workDisplay.display")}
      triggerClassName="button work-display-trigger"
      trigger={
        <>
          <WorkbenchIcon name={layoutIcons[layout]} />
          {t("workDisplay.display")}
          <Chevron />
        </>
      }
      placement="bottom-end"
      groups={groups}
    />
  );
}

export function WorkStatusColumn({
  label,
  count,
  kind,
  value,
  children,
}: {
  label: string;
  count: number;
  kind: "claim" | "task" | "issue";
  value: string;
  children: ReactNode;
}) {
  return (
    <section className="board-column" aria-label={label}>
      <header>
        <StatusMark kind={kind} value={value} label={label} />
        <span>{label}</span>
        <span>{count}</span>
      </header>
      {children}
    </section>
  );
}

export function WorkTable({
  label,
  columns,
  selectionLabel,
  children,
}: {
  label: string;
  columns: string[];
  selectionLabel?: string;
  children: ReactNode;
}) {
  return (
    <div className="page-body work-display-grid">
      <div className="table-wrap" role="region" aria-label={label} tabIndex={0}>
        <table className="table" aria-label={label}>
          <thead>
            <tr>
              {selectionLabel && (
                <th className="work-selection-cell" scope="col">
                  <span className="sr-only">{selectionLabel}</span>
                </th>
              )}
              {columns.map((column) => (
                <th key={column} scope="col">
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>{children}</tbody>
        </table>
      </div>
    </div>
  );
}
