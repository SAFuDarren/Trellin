import { useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { clampColumnWidth, readColumnWidths, writeColumnWidths } from "../shell/savedViews";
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

export type WorkDisplayOptions = {
  sort: WorkSort;
  group: WorkGroup;
  hiddenColumns: string[];
};
const DEFAULT_WORK_OPTIONS: WorkDisplayOptions = { sort: "updated", group: "none", hiddenColumns: [] };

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
        hiddenColumns: Array.isArray(saved.hiddenColumns)
          ? saved.hiddenColumns.filter((item): item is string => typeof item === "string")
          : [],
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
  columns,
}: {
  layout: WorkLayout;
  onChange: (layout: WorkLayout) => void;
  options?: WorkDisplayOptions;
  onOptionsChange?: (options: WorkDisplayOptions) => void;
  columns?: { id: string; label: string }[];
}) {
  const { t } = useTranslation();
  const toggleColumn = (id: string) => {
    if (!options || !onOptionsChange) return;
    const set = new Set(options.hiddenColumns);
    if (set.has(id)) set.delete(id);
    else set.add(id);
    onOptionsChange({ ...options, hiddenColumns: [...set] });
  };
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
          ...(columns?.length
            ? [
                {
                  label: t("workDisplay.columns"),
                  multiple: true,
                  options: columns.map((column) => ({
                    id: `col:${column.id}`,
                    label: column.label,
                    current: !options.hiddenColumns.includes(column.id),
                    onSelect: () => toggleColumn(column.id),
                  })),
                },
              ]
            : []),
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
  columnKeys,
  widthKey,
  selectionLabel,
  children,
}: {
  label: string;
  columns: string[];
  columnKeys?: string[];
  widthKey?: string;
  selectionLabel?: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const [widths, setWidths] = useState<Record<string, number>>(() => (widthKey ? readColumnWidths(widthKey) : {}));

  function updateWidth(key: string, value: number) {
    const clamped = clampColumnWidth(value);
    setWidths((current) => {
      const next = { ...current, [key]: clamped };
      if (widthKey) writeColumnWidths(widthKey, next);
      return next;
    });
  }

  function startResize(event: PointerEvent<HTMLDivElement>, key: string) {
    const th = event.currentTarget.closest("th");
    if (!th) return;
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = th.getBoundingClientRect().width;
    const handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId);
    const onMove = (moveEvent: globalThis.PointerEvent) => {
      const next = clampColumnWidth(startWidth + (moveEvent.clientX - startX));
      setWidths((current) => ({ ...current, [key]: next }));
    };
    const onUp = (upEvent: globalThis.PointerEvent) => {
      handle.removeEventListener("pointermove", onMove);
      handle.removeEventListener("pointerup", onUp);
      handle.removeEventListener("pointercancel", onUp);
      updateWidth(key, startWidth + (upEvent.clientX - startX));
    };
    handle.addEventListener("pointermove", onMove);
    handle.addEventListener("pointerup", onUp);
    handle.addEventListener("pointercancel", onUp);
  }

  function handleResizeKey(event: KeyboardEvent<HTMLDivElement>, key: string) {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    const th = event.currentTarget.closest("th");
    if (!th) return;
    event.preventDefault();
    const delta = event.key === "ArrowRight" ? 16 : -16;
    updateWidth(key, th.getBoundingClientRect().width + delta);
  }

  return (
    <div className="page-body work-display-grid">
      <div className="table-wrap" role="region" aria-label={label} tabIndex={0}>
        <table className="table" aria-label={label}>
          {widthKey && columnKeys && (
            <colgroup>
              {selectionLabel && <col className="work-selection-col" />}
              {columnKeys.map((key) => (
                <col key={key} style={widths[key] ? { width: `${widths[key]}px` } : undefined} />
              ))}
            </colgroup>
          )}
          <thead>
            <tr>
              {selectionLabel && (
                <th className="work-selection-cell" scope="col">
                  <span className="sr-only">{selectionLabel}</span>
                </th>
              )}
              {columns.map((column, index) => {
                const key = columnKeys?.[index];
                return (
                  <th
                    key={key ?? column}
                    scope="col"
                    aria-label={widthKey && key ? column : undefined}
                    className={widthKey && key ? "work-resizable-th" : undefined}
                  >
                    {column}
                    {widthKey && key && (
                      <div
                        className="work-col-resizer"
                        role="separator"
                        aria-orientation="vertical"
                        aria-label={t("workDisplay.resizeColumn", { column })}
                        tabIndex={0}
                        onPointerDown={(event) => startResize(event, key)}
                        onKeyDown={(event) => handleResizeKey(event, key)}
                      />
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>{children}</tbody>
        </table>
      </div>
    </div>
  );
}
