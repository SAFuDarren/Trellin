// SPDX-License-Identifier: Apache-2.0
import { useId, useRef, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { SHORTCUTS } from "../shortcuts";
import { FloatingLayer } from "./FloatingLayer";
import { OptionContent } from "./OptionContent";
import { Popover } from "./Popover";
import {
  fold,
  shortcutOption,
  type ContextMenuAnchor,
  type Dismiss,
  type Edge,
  type FloatingGroup,
  type FloatingOption,
  type FloatingTrigger,
} from "./floating";
import "../styles/floating-controls.css";

/**
 * Props enabling context-menu open on right-click, ContextMenu key, or Shift+F10.
 */
export function contextMenuProps(onOpen: (anchor: ContextMenuAnchor) => void) {
  return {
    "aria-haspopup": "menu" as const,
    "aria-keyshortcuts": `${SHORTCUTS.contextMenuKey} ${SHORTCUTS.contextMenu}`,
    onContextMenu(event: MouseEvent<HTMLButtonElement>) {
      if (event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      const pointer = event.button !== 0 || event.ctrlKey || event.clientX !== 0 || event.clientY !== 0;
      onOpen({
        element: event.currentTarget,
        point: pointer ? { x: event.clientX, y: event.clientY } : undefined,
      });
    },
    onKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
      if (
        event.defaultPrevented ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.nativeEvent.isComposing ||
        event.keyCode === 229 ||
        !(event.key === SHORTCUTS.contextMenuKey || (event.shiftKey && event.key === SHORTCUTS.contextWithShift))
      ) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      onOpen({ element: event.currentTarget });
    },
  };
}

function MenuContent({
  id,
  label,
  groups,
  edge,
  onSelect,
  dismiss,
}: {
  id: string;
  label: string;
  groups: FloatingGroup[];
  edge: Edge;
  onSelect?: (id: string) => void;
  dismiss: Dismiss;
}) {
  const typeahead = useRef({ text: "", at: 0 });
  const nonemptyGroups = groups.filter(({ options }) => options.length > 0);
  const options = nonemptyGroups.flatMap((group) => group.options);
  const available = options.filter((option) => !option.disabled);
  const initialOptions = available.length ? available : options;
  const initial = edge === "first" ? initialOptions[0]?.id : initialOptions.at(-1)?.id;
  function handleKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    const shortcut = shortcutOption(event, available);
    if (shortcut) {
      event.preventDefault();
      choose(shortcut);
      return;
    }
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const elements = Array.from(event.currentTarget.querySelectorAll<HTMLElement>("[data-menu-option]"));
    if (elements.length === 0) return;
    const current = elements.findIndex((element) => element === document.activeElement);
    let next: HTMLElement | undefined;
    switch (event.key) {
      case "ArrowDown":
        next = elements[(current + 1) % elements.length];
        break;
      case "ArrowUp":
        next = elements[(Math.max(current, 0) + elements.length - 1) % elements.length];
        break;
      case "Home":
        next = elements[0];
        break;
      case "End":
        next = elements.at(-1);
        break;
      default: {
        if (event.key.length !== 1 || event.key === " ") return;
        const key = fold(event.key);
        const now = performance.now();
        const previous = now - typeahead.current.at < 500 ? typeahead.current.text : "";
        const query = previous === key ? key : previous + key;
        typeahead.current = { text: query, at: now };
        next = [...elements.slice(current + 1), ...elements.slice(0, current + 1)].find((element) =>
          fold(element.dataset.menuOption ?? "").startsWith(query),
        );
      }
    }
    if (next) {
      event.preventDefault();
      next.focus();
    }
  }

  function choose(option: FloatingOption) {
    if (option.disabled) return;
    dismiss();
    option.onSelect?.();
    onSelect?.(option.id);
  }

  return (
    <div
      id={id}
      role="menu"
      aria-label={label}
      data-floating-focus={initial === undefined ? "" : undefined}
      tabIndex={-1}
      onKeyDown={handleKey}
    >
      {nonemptyGroups.map(({ label: groupLabel, options, multiple }, groupIndex) => (
        <div key={groupIndex} role="presentation">
          {groupIndex > 0 && <div className="floating-separator" role="separator" />}
          <div role="group" aria-label={groupLabel}>
            {groupLabel && (
              <div className="floating-group-label" aria-hidden="true">
                {groupLabel}
              </div>
            )}
            {options.map((option) => {
              const attributes = {
                className: "floating-option",
                tabIndex: -1,
                "data-menu-option": option.label,
                "data-floating-focus": initial === option.id ? "" : undefined,
                "data-destructive": option.destructive || undefined,
                "aria-label": option.count === undefined ? option.label : `${option.label} ${option.count}`,
                "aria-description": option.detail,
                "aria-disabled": option.disabled || undefined,
                "aria-keyshortcuts": option.shortcut,
              };
              const content = <OptionContent option={option} checked={option.current} />;
              if (option.href && !option.disabled) {
                return (
                  <a
                    key={option.id}
                    {...attributes}
                    href={option.href}
                    role="menuitem"
                    aria-current={option.current ? "page" : undefined}
                    onClick={(event) => {
                      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
                      choose(option);
                    }}
                  >
                    {content}
                  </a>
                );
              }
              return (
                <button
                  key={option.id}
                  {...attributes}
                  type="button"
                  role={option.current === undefined ? "menuitem" : multiple ? "menuitemcheckbox" : "menuitemradio"}
                  aria-checked={option.current}
                  onClick={() => choose(option)}
                >
                  {content}
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

export function Menu({
  groups,
  onSelect,
  intro,
  ...trigger
}: FloatingTrigger & { groups: FloatingGroup[]; onSelect?: (id: string) => void; intro?: ReactNode }) {
  const id = useId();
  return (
    <Popover {...trigger} panelId={id} popup="menu">
      {(dismiss, edge) => (
        <>
          {intro}
          <MenuContent
            id={id}
            label={trigger.label}
            groups={groups}
            edge={edge}
            onSelect={onSelect}
            dismiss={dismiss}
          />
        </>
      )}
    </Popover>
  );
}

export function ContextMenu({
  anchor,
  label,
  groups,
  onDismiss,
}: {
  anchor: ContextMenuAnchor;
  label: string;
  groups: FloatingGroup[];
  onDismiss: () => void;
}) {
  const id = useId();
  return (
    <FloatingLayer element={anchor.element} point={anchor.point} dismissOnAnchor onDismiss={onDismiss}>
      {(dismiss) => <MenuContent id={id} label={label} groups={groups} edge="first" dismiss={dismiss} />}
    </FloatingLayer>
  );
}
