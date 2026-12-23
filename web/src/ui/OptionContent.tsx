// SPDX-License-Identifier: Apache-2.0
import { formatShortcut } from "../shortcuts";
import type { FloatingOption } from "./floating";

export function OptionContent({ option, checked }: { option: FloatingOption; checked?: boolean }) {
  return (
    <>
      {option.icon && (
        <span className="floating-option-icon" aria-hidden="true">
          {option.icon}
        </span>
      )}
      <span className="floating-option-text">
        <span>{option.label}</span>
        {option.detail && <small>{option.detail}</small>}
      </span>
      {option.shortcut && (
        <kbd className="floating-shortcut" aria-hidden="true">
          {formatShortcut(option.shortcut)}
        </kbd>
      )}
      {option.count !== undefined && <span className="floating-count">{option.count}</span>}
      {checked && <span className="floating-check" aria-hidden="true" />}
    </>
  );
}
