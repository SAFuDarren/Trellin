// SPDX-License-Identifier: Apache-2.0
import { useId, type ReactNode } from "react";
import "./primitives.css";

export type FieldProps = {
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  /** Optional explicit control id; generated automatically when omitted. */
  htmlFor?: string;
  className?: string;
  children: (controlProps: { id: string; "aria-describedby"?: string; "aria-invalid"?: true }) => ReactNode;
};

/**
 * Shared labeled form field wrapper (#226).
 *
 * Keyboard & a11y: binds `<label htmlFor>` to the control, wires `hint` and `error` messages
 * through `aria-describedby`, sets `aria-invalid` when `error` is present, and announces errors
 * with `role="alert"`.
 */
export function Field({ label, hint, error, htmlFor, className, children }: FieldProps) {
  const generatedId = useId();
  const id = htmlFor ?? generatedId;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;
  const classes = ["ui-field", error ? "ui-field-error" : "", className ?? ""].filter(Boolean).join(" ");

  return (
    <div className={classes}>
      <label className="ui-field-label" htmlFor={id}>
        {label}
      </label>
      {children({ id, "aria-describedby": describedBy, "aria-invalid": error ? true : undefined })}
      {hint && (
        <p id={hintId} className="ui-field-hint">
          {hint}
        </p>
      )}
      {error && (
        <p id={errorId} className="ui-field-error-text" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
