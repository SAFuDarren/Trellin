import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "../ui/Button";
import { Menu, type FloatingGroup } from "./FloatingControls";
import { WorkbenchIcon } from "./Icons";
import { CLAIM_SORTS, REVIEW_FILTERS, type ClaimSort, type ReviewFilter } from "../workbench/claimBoard";
import { statusText } from "../workbench/text";
import { domainName } from "../workbench/domains";
import "../styles/research-board.css";

// #326: one row of controls above the board. Filters pick which claims show; Display picks how they are laid out.

const LAYOUTS = ["lanes", "board", "list", "table"] as const;
const DENSITIES = ["comfortable", "compact"] as const;
const PROVED = ["cards", "rows"] as const;
const PER_CELL = [3, 5, 0] as const;

export type BoardLayout = (typeof LAYOUTS)[number];
export type BoardDisplay = {
  layout: BoardLayout;
  density: (typeof DENSITIES)[number];
  proved: (typeof PROVED)[number];
  perCell: (typeof PER_CELL)[number];
  sort: ClaimSort;
  hiddenColumns: string[];
};

export const DEFAULT_DISPLAY: BoardDisplay = {
  layout: "lanes",
  density: "compact",
  proved: "rows",
  perCell: 3,
  sort: "default",
  hiddenColumns: [],
};
const DISPLAY_KEY = "trellin.claims.display";

function readDisplay(): BoardDisplay {
  try {
    const saved = JSON.parse(window.localStorage.getItem(DISPLAY_KEY) ?? "{}") as Partial<BoardDisplay>;
    return {
      layout: LAYOUTS.find((value) => value === saved.layout) ?? DEFAULT_DISPLAY.layout,
      density: DENSITIES.find((value) => value === saved.density) ?? DEFAULT_DISPLAY.density,
      proved: PROVED.find((value) => value === saved.proved) ?? DEFAULT_DISPLAY.proved,
      perCell: PER_CELL.find((value) => value === saved.perCell) ?? DEFAULT_DISPLAY.perCell,
      sort: CLAIM_SORTS.find((value) => value === saved.sort) ?? DEFAULT_DISPLAY.sort,
      hiddenColumns: Array.isArray(saved.hiddenColumns)
        ? saved.hiddenColumns.filter((item): item is string => typeof item === "string")
        : [],
    };
  } catch {
    return DEFAULT_DISPLAY;
  }
}

export function useBoardDisplay() {
  const [display, setDisplay] = useState(readDisplay);
  function change(next: BoardDisplay) {
    setDisplay(next);
    try {
      window.localStorage.setItem(DISPLAY_KEY, JSON.stringify(next));
    } catch {
      // The choice still applies to this window when preference storage is unavailable.
    }
  }
  return [display, change] as const;
}

/** Domains collapsed on the board, kept across visits. */
export function useCollapsedLanes() {
  const key = "trellin.claims.collapsed";
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(() => {
    try {
      const saved = JSON.parse(window.localStorage.getItem(key) ?? "[]");
      return new Set(Array.isArray(saved) ? saved.filter((item): item is string => typeof item === "string") : []);
    } catch {
      return new Set();
    }
  });
  function toggle(lane: string) {
    const next = new Set(collapsed);
    if (next.has(lane)) next.delete(lane);
    else next.add(lane);
    setCollapsed(next);
    try {
      window.localStorage.setItem(key, JSON.stringify([...next]));
    } catch {
      // Collapsing still applies to this window.
    }
  }
  return [collapsed, toggle] as const;
}

export type BoardFilters = {
  domain: string | null;
  domains: string[];
  statuses: ReadonlySet<string>;
  allStatuses: string[];
  review: ReviewFilter;
  search: string;
};

export function BoardControls({
  filters,
  display,
  onDomain,
  onToggleStatus,
  onReview,
  onSearch,
  onDisplay,
  onNew,
  savedViews,
}: {
  filters: BoardFilters;
  display: BoardDisplay;
  onDomain: (domain: string | null) => void;
  onToggleStatus: (status: string) => void;
  onReview: (review: ReviewFilter) => void;
  onSearch: (text: string) => void;
  onDisplay: (display: BoardDisplay) => void;
  onNew?: () => void;
  savedViews?: ReactNode;
}) {
  const { t } = useTranslation();
  const [searching, setSearching] = useState(Boolean(filters.search));
  const active = Number(filters.domain !== null) + filters.statuses.size + Number(filters.review !== "all");
  const toggleColumn = (id: string) => {
    const next = new Set(display.hiddenColumns);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onDisplay({ ...display, hiddenColumns: [...next] });
  };

  const filterGroups: FloatingGroup[] = [
    {
      label: t("researchBoard.filter.domain"),
      options: [
        {
          id: "domain",
          label: t("researchBoard.filter.anyDomain"),
          current: filters.domain === null,
          onSelect: () => onDomain(null),
        },
        ...filters.domains.map((domain) => ({
          id: "domain:" + domain,
          label: domainName(t, domain),
          current: filters.domain === domain,
          onSelect: () => onDomain(domain),
        })),
      ],
    },
    {
      label: t("researchBoard.filter.status"),
      multiple: true,
      options: filters.allStatuses.map((status) => ({
        id: "status:" + status,
        label: statusText(t, status),
        current: filters.statuses.has(status),
        onSelect: () => onToggleStatus(status),
      })),
    },
    {
      label: t("researchBoard.filter.review"),
      options: REVIEW_FILTERS.map((value) => ({
        id: "review:" + value,
        label: t(`researchBoard.filter.reviews.${value}`),
        current: filters.review === value,
        onSelect: () => onReview(value),
      })),
    },
  ];

  const displayGroups: FloatingGroup[] = [
    {
      label: t("researchBoard.display.layout"),
      options: LAYOUTS.map((layout) => ({
        id: "layout:" + layout,
        label: t(`researchBoard.display.layouts.${layout}`),
        current: display.layout === layout,
        onSelect: () => onDisplay({ ...display, layout }),
      })),
    },
    {
      label: t("researchBoard.display.sort"),
      options: CLAIM_SORTS.map((sort) => ({
        id: "sort:" + sort,
        label: t(`researchBoard.display.sorts.${sort}`),
        current: display.sort === sort,
        onSelect: () => onDisplay({ ...display, sort }),
      })),
    },
    {
      label: t("researchBoard.display.density"),
      options: DENSITIES.map((density) => ({
        id: "density:" + density,
        label: t(`researchBoard.display.densities.${density}`),
        current: display.density === density,
        onSelect: () => onDisplay({ ...display, density }),
      })),
    },
    {
      label: t("researchBoard.display.proved"),
      options: PROVED.map((proved) => ({
        id: "proved:" + proved,
        label: t(`researchBoard.display.provedAs.${proved}`),
        current: display.proved === proved,
        onSelect: () => onDisplay({ ...display, proved }),
      })),
    },
    {
      label: t("researchBoard.display.perCell"),
      options: PER_CELL.map((perCell) => ({
        id: "per-cell:" + perCell,
        label: perCell ? t("researchBoard.display.cards", { count: perCell }) : t("researchBoard.display.allCards"),
        current: display.perCell === perCell,
        onSelect: () => onDisplay({ ...display, perCell }),
      })),
    },
    {
      label: t("workDisplay.columns"),
      multiple: true,
      options: [
        {
          id: "col:domain",
          label: t("workDisplay.domain"),
          current: !display.hiddenColumns.includes("domain"),
          onSelect: () => toggleColumn("domain"),
        },
        {
          id: "col:progress",
          label: t("workDisplay.progress"),
          current: !display.hiddenColumns.includes("progress"),
          onSelect: () => toggleColumn("progress"),
        },
      ],
    },
    {
      options: [{ id: "reset", label: t("researchBoard.display.reset"), onSelect: () => onDisplay(DEFAULT_DISPLAY) }],
    },
  ];

  return (
    <div className="board-controls">
      {searching ? (
        <label className="board-search">
          <WorkbenchIcon name="search" />
          <span className="sr-only">{t("researchBoard.search")}</span>
          <input
            type="search"
            value={filters.search}
            placeholder={t("researchBoard.searchPlaceholder")}
            autoFocus
            onChange={(event) => onSearch(event.target.value)}
            onKeyDown={(event) => {
              if (event.key !== "Escape") return;
              onSearch("");
              setSearching(false);
            }}
            onBlur={() => {
              if (!filters.search) setSearching(false);
            }}
          />
        </label>
      ) : (
        <Button
          unstyled
          className="icon-button"
          aria-label={t("researchBoard.search")}
          title={t("researchBoard.search")}
          onClick={() => setSearching(true)}
        >
          <WorkbenchIcon name="search" />
        </Button>
      )}
      <Menu
        label={active ? t("researchBoard.filter.active", { count: active }) : t("researchBoard.filter.label")}
        triggerClassName="button board-control"
        dataCurrent={active > 0}
        placement="bottom-end"
        trigger={
          <>
            <WorkbenchIcon name="filter" />
            {active ? t("researchBoard.filter.active", { count: active }) : t("researchBoard.filter.label")}
          </>
        }
        groups={filterGroups}
      />
      <Menu
        label={t("researchBoard.display.label")}
        triggerClassName="button board-control"
        placement="bottom-end"
        trigger={
          <>
            <WorkbenchIcon name="display" />
            {t("researchBoard.display.label")}
          </>
        }
        groups={displayGroups}
      />
      {savedViews}
      {onNew && (
        <Button unstyled className="button primary" onClick={onNew}>
          <WorkbenchIcon name="add" />
          {t("researchBoard.newClaim")}
        </Button>
      )}
    </div>
  );
}

/** Each active condition as a removable chip; nothing renders while no filter is set. */
export function BoardFilterChips({
  filters,
  onDomain,
  onToggleStatus,
  onReview,
  onSearch,
  onClear,
}: {
  filters: BoardFilters;
  onDomain: (domain: string | null) => void;
  onToggleStatus: (status: string) => void;
  onReview: (review: ReviewFilter) => void;
  onSearch: (text: string) => void;
  onClear: () => void;
}) {
  const { t } = useTranslation();
  const chips = [
    ...(filters.search.trim()
      ? [
          {
            id: "search",
            label: t("researchBoard.chips.search", { text: filters.search.trim() }),
            remove: () => onSearch(""),
          },
        ]
      : []),
    ...(filters.domain !== null
      ? [
          {
            id: "domain",
            label: t("researchBoard.chips.domain", { domain: domainName(t, filters.domain) }),
            remove: () => onDomain(null),
          },
        ]
      : []),
    ...[...filters.statuses].map((status) => ({
      id: "status:" + status,
      label: t("researchBoard.chips.status", { status: statusText(t, status) }),
      remove: () => onToggleStatus(status),
    })),
    ...(filters.review !== "all"
      ? [
          {
            id: "review",
            label: t("researchBoard.chips.review", { review: t(`researchBoard.filter.reviews.${filters.review}`) }),
            remove: () => onReview("all"),
          },
        ]
      : []),
  ];
  if (!chips.length) return null;
  return (
    <div className="board-chips" role="group" aria-label={t("researchBoard.chips.label")}>
      {chips.map((chip) => (
        <span className="board-chip" key={chip.id}>
          {chip.label}
          <Button unstyled aria-label={t("researchBoard.chips.remove", { label: chip.label })} onClick={chip.remove}>
            <WorkbenchIcon name="cancel" />
          </Button>
        </span>
      ))}
      <Button unstyled className="link-button" onClick={onClear}>
        {t("researchBoard.chips.clear")}
      </Button>
    </div>
  );
}
