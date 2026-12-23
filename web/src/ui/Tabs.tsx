// SPDX-License-Identifier: Apache-2.0
import { useId, useRef, type KeyboardEvent, type ReactNode } from "react";
import "./primitives.css";

export type TabItem = {
  id: string;
  label: ReactNode;
  disabled?: boolean;
};

export type TabsProps = {
  label: string;
  items: readonly TabItem[];
  value: string;
  onChange: (id: string) => void;
  className?: string;
  children?: ReactNode;
};

/**
 * Shared accessible tablist (#226).
 *
 * Keyboard & a11y: roving `tabIndex` with `ArrowLeft`/`ArrowRight`, `Home`, and `End` moving focus
 * and selecting the next enabled tab; active tab exposes `aria-selected="true"`.
 */
export function Tabs({ label, items, value, onChange, className, children }: TabsProps) {
  const groupId = useId();
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const enabledIndices = items.flatMap((item, index) => (item.disabled ? [] : [index]));

  function moveFocus(currentIndex: number, step: 1 | -1 | "first" | "last") {
    if (!enabledIndices.length) return;
    let nextIndex: number;
    if (step === "first") nextIndex = enabledIndices[0]!;
    else if (step === "last") nextIndex = enabledIndices[enabledIndices.length - 1]!;
    else {
      const pos = enabledIndices.indexOf(currentIndex);
      const wrapped = (pos + step + enabledIndices.length) % enabledIndices.length;
      nextIndex = enabledIndices[wrapped]!;
    }
    const target = items[nextIndex];
    if (!target) return;
    onChange(target.id);
    refs.current[nextIndex]?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key === "ArrowRight") {
      event.preventDefault();
      moveFocus(index, 1);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      moveFocus(index, -1);
    } else if (event.key === "Home") {
      event.preventDefault();
      moveFocus(index, "first");
    } else if (event.key === "End") {
      event.preventDefault();
      moveFocus(index, "last");
    }
  }

  const classes = ["ui-tabs", className ?? ""].filter(Boolean).join(" ");
  return (
    <div className={classes}>
      <div className="ui-tablist" role="tablist" aria-label={label}>
        {items.map((item, index) => {
          const selected = item.id === value;
          return (
            <button
              key={item.id}
              ref={(element) => {
                refs.current[index] = element;
              }}
              id={`${groupId}-tab-${item.id}`}
              type="button"
              role="tab"
              className="ui-tab"
              aria-selected={selected}
              aria-controls={children ? `${groupId}-panel` : undefined}
              tabIndex={selected ? 0 : -1}
              disabled={item.disabled}
              onClick={() => onChange(item.id)}
              onKeyDown={(event) => handleKeyDown(event, index)}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      {children && (
        <div
          id={`${groupId}-panel`}
          role="tabpanel"
          aria-labelledby={`${groupId}-tab-${value}`}
          className="ui-tabpanel"
        >
          {children}
        </div>
      )}
    </div>
  );
}
