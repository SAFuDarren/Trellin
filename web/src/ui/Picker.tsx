// SPDX-License-Identifier: Apache-2.0
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { OptionContent } from "./OptionContent";
import { Popover } from "./Popover";
import {
  fold,
  shortcutOption,
  type Dismiss,
  type Edge,
  type FloatingGroup,
  type FloatingOption,
  type FloatingTrigger,
} from "./floating";
import "../styles/floating-controls.css";

/**
 * Searchable combobox/listbox picker with diacritic-insensitive matching and keyboard navigation.
 * Keyboard: ArrowUp/ArrowDown move active highlight; Enter selects; Escape dismisses.
 */
export function PickerContent({
  groups,
  searchLabel,
  searchAction,
  emptyLabel,
  value,
  footer,
  limit,
  filterText,
  edge = "first",
  onQueryChange,
  onChoose,
}: {
  groups: FloatingGroup[];
  searchLabel: string;
  searchAction?: ReactNode;
  emptyLabel: string;
  value?: string;
  footer?: ReactNode;
  limit?: { perGroup: number; label: string };
  filterText?: (query: string) => string;
  edge?: Edge;
  onQueryChange?: (query: string) => void;
  onChoose: (option: FloatingOption) => void;
}) {
  const id = useId();
  const listRef = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState("");
  const [highlight, setHighlight] = useState(value);
  const search = filterText?.(query) ?? query;
  const matches = useMemo(() => {
    const terms = fold(search.trim()).split(/\s+/);
    return groups
      .map((group) => ({
        ...group,
        options: group.options.filter((option) => {
          const haystack = fold(option.matchText ?? [option.label, option.detail, option.searchText].join(" "));
          return terms.every((term) => haystack.includes(term));
        }),
      }))
      .filter((group) => group.options.length > 0);
  }, [groups, search]);
  const filtered = limit
    ? matches.map((group) => ({ ...group, options: group.options.slice(0, limit.perGroup) }))
    : matches;
  const hasMore = limit && matches.some((group) => group.options.length > limit.perGroup);
  const options = filtered.flatMap((group) => group.options);
  const enabled = options.filter((option) => !option.disabled);
  const active = enabled.find((option) => option.id === highlight) ?? (edge === "first" ? enabled[0] : enabled.at(-1));
  const optionId = (option: FloatingOption) => `${id}-${encodeURIComponent(option.id)}`;
  const activeId = active ? optionId(active) : undefined;

  useEffect(() => {
    const list = listRef.current;
    const row = activeId ? document.getElementById(activeId) : null;
    if (row && list?.contains(row)) row.scrollIntoView?.({ block: "nearest" });
  }, [activeId]);

  function handleKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    const shortcut = shortcutOption(event, enabled);
    if (shortcut) {
      event.preventDefault();
      onChoose(shortcut);
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      if (active) onChoose(active);
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const direction = event.key === "ArrowDown" ? 1 : -1;
      const index = active ? enabled.indexOf(active) : 0;
      const next = enabled[(index + direction + enabled.length) % enabled.length];
      if (next) setHighlight(next.id);
    }
  }

  return (
    <>
      <div className="floating-search">
        <input
          type="search"
          role="combobox"
          aria-label={searchLabel}
          aria-expanded="true"
          aria-controls={id}
          aria-autocomplete="list"
          aria-activedescendant={activeId}
          autoComplete="off"
          data-floating-focus=""
          placeholder={searchLabel}
          value={query}
          onChange={(event) => {
            const nextQuery = event.target.value;
            setQuery(nextQuery);
            setHighlight(undefined);
            onQueryChange?.(nextQuery);
          }}
          onKeyDown={handleKey}
        />
        {searchAction}
      </div>
      <div id={id} ref={listRef} className="floating-results" role="listbox" aria-label={searchLabel}>
        {filtered.map(({ label: groupLabel, options }, groupIndex) => (
          <div key={groupIndex} role="group" aria-label={groupLabel}>
            {groupLabel && (
              <div className="floating-group-label" aria-hidden="true">
                {groupLabel}
              </div>
            )}
            {options.map((option) => (
              <button
                key={option.id}
                id={optionId(option)}
                type="button"
                role="option"
                aria-label={option.label}
                aria-description={option.detail}
                aria-selected={option.id === value}
                aria-disabled={option.disabled || undefined}
                aria-keyshortcuts={option.shortcut}
                tabIndex={-1}
                className="floating-option"
                data-highlighted={option.id === active?.id || undefined}
                disabled={option.disabled}
                onPointerEnter={(event) => {
                  if (event.pointerType === "mouse") setHighlight(option.id);
                }}
                onPointerMove={(event) => {
                  if (event.pointerType === "mouse") setHighlight(option.id);
                }}
                onClick={() => onChoose(option)}
              >
                <OptionContent option={option} checked={option.id === value} />
              </button>
            ))}
          </div>
        ))}
      </div>
      {options.length === 0 && (
        <p className="floating-empty" role="status">
          {emptyLabel}
        </p>
      )}
      {hasMore && (
        <p className="floating-limit" role="status">
          {limit.label}
        </p>
      )}
      {footer && <div className="floating-footer">{footer}</div>}
    </>
  );
}

export function Picker({
  groups,
  searchLabel,
  emptyLabel,
  value,
  footer,
  onSelect,
  focusOnSelect = true,
  ...trigger
}: FloatingTrigger & {
  groups: FloatingGroup[];
  searchLabel: string;
  emptyLabel: string;
  value?: string;
  footer?: ReactNode | ((dismiss: Dismiss) => ReactNode);
  onSelect?: (id: string) => void;
  focusOnSelect?: boolean;
}) {
  const id = useId();
  const selectedLabel = groups.flatMap((group) => group.options).find((option) => option.id === value)?.label;
  return (
    <Popover {...trigger} panelId={id} popup="dialog" selectedLabel={selectedLabel}>
      {(dismiss, edge) => (
        <PickerContent
          groups={groups}
          searchLabel={searchLabel}
          emptyLabel={emptyLabel}
          value={value}
          footer={typeof footer === "function" ? footer(dismiss) : footer}
          edge={edge}
          onChoose={(option) => {
            dismiss(focusOnSelect);
            option.onSelect?.();
            onSelect?.(option.id);
          }}
        />
      )}
    </Popover>
  );
}
