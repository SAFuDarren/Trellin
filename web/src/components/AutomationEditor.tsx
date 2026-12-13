import { useId, useLayoutEffect, useMemo, useState, type ComponentPropsWithoutRef } from "react";
import { useTranslation } from "react-i18next";
import type { AutomationAction, AutomationDraft, AutomationInput, AutomationTemplates } from "../api/automation";
import "../styles/automation.css";

const actions: AutomationAction[] = ["lean-reuse", "observe", "proof"];
const limits = {
  priority: { min: -100, max: 100, label: "automation.editor.priority" },
  max_rounds: { min: 1, max: 4, label: "automation.fields.rounds" },
  proof_max_attempts: { min: 1, max: 4, label: "automation.editor.attempts" },
  proof_timeout_seconds: { min: 1, max: 240, label: "automation.editor.timeout" },
};
type Field = keyof typeof limits;

function RequiredChoice({ prompt, children, ...props }: ComponentPropsWithoutRef<"select"> & { prompt: string }) {
  return (
    // trellin-native: Use form validation, keyboard type-ahead and Escape without opening a second dialog.
    <select {...props} required>
      <option value="">{prompt}</option>
      {children}
    </select>
  );
}

function proofFields(initial?: AutomationDraft) {
  return {
    max_rounds: String(initial?.max_rounds ?? 1),
    proof_max_attempts: String(initial?.proof_max_attempts ?? 1),
    proof_timeout_seconds: String(initial?.proof_timeout_seconds ?? 60),
  };
}

/** Editing is local. The host can propose only an input scoped to the current claim and action. */
export function AutomationEditor({
  templates,
  initial,
  busy,
  onChange,
}: {
  templates: AutomationTemplates;
  initial: AutomationDraft;
  busy: boolean;
  onChange: (input: AutomationInput | null) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [claimId, setClaimId] = useState(initial.claim_id);
  const [action, setAction] = useState(initial.template);
  const [values, setValues] = useState(() => ({
    priority: String(initial.priority ?? 0),
    ...proofFields(initial.template === "proof" ? initial : undefined),
  }));

  const choices = new Map(
    templates.templates.flatMap((entry) => entry.claims.map((claim) => [claim.claim_id, claim] as const)),
  );
  const preset = templates.templates.find((entry) => entry.id === (action === "proof" ? "observe" : action));
  const claim = preset?.claims.find((entry) => entry.claim_id === claimId);
  const statement = (claim ?? choices.get(claimId))?.statement?.trim();
  const packet = claim?.packet_id;
  const lean = claim?.lean_statement_id;
  const missing = claim?.missing ?? (!packet ? "basis" : action === "lean-reuse" && !lean ? "lean_statement" : null);
  function unavailable() {
    if (!claimId || !action) return null;
    if (!claim) return "automation.errors.missing";
    if (missing) return `automation.missing.${missing}`;
    if (action === "proof" && !claim.proof_available) return "automation.editor.proofUnavailable";
    return null;
  }
  const reason = unavailable();
  function integer(name: Field) {
    const { min, max } = limits[name];
    const raw = values[name];
    const number = Number(raw);
    return /^-?\d+$/.test(raw) && Number.isInteger(number) && number >= min && number <= max ? number : null;
  }
  const priority = integer("priority");
  const rounds = integer("max_rounds");
  const attempts = integer("proof_max_attempts");
  const timeout = integer("proof_timeout_seconds");
  const seconds = rounds && attempts && timeout ? rounds * (attempts * timeout + 2) : null;

  // Rebuild from the active controls so proof limits and Lean IDs never cross action boundaries.
  const input = useMemo<AutomationInput | null>(() => {
    if (!claimId || !action || !packet || reason || priority === null) return null;
    const base = { claim_id: claimId, template: action, packet_id: packet, priority };
    if (action === "lean-reuse") return lean ? { ...base, lean_statement_id: lean } : null;
    if (action === "observe") return base;
    if (!rounds || !attempts || !timeout || !seconds || seconds > 36000) return null;
    return {
      ...base,
      max_rounds: rounds,
      proof_max_attempts: attempts,
      proof_timeout_seconds: timeout,
      budget_seconds: seconds,
    };
  }, [action, claimId, packet, lean, reason, priority, rounds, attempts, timeout, seconds]);

  useLayoutEffect(() => {
    onChange(input);
  }, [input, onChange]);

  function numberField(name: Field) {
    const { min, max, label } = limits[name];
    const invalid = integer(name) === null;
    const fieldId = id + name;
    return (
      <div className="project-entry-field">
        <label htmlFor={fieldId}>{t(label)}</label>
        <input
          name={name}
          id={fieldId}
          type="number"
          min={min}
          max={max}
          step={1}
          required
          aria-invalid={invalid}
          aria-describedby={invalid ? fieldId + "-error" : undefined}
          value={values[name]}
          onChange={(event) => setValues({ ...values, [name]: event.currentTarget.value })}
        />
        {invalid && (
          <span className="automation-editor-error" id={fieldId + "-error"}>
            {t("automation.editor.integer", { min, max })}
          </span>
        )}
      </div>
    );
  }

  if (!choices.size) return <p className="project-entry-note">{t("automation.noClaims")}</p>;
  return (
    <fieldset className="automation-editor" disabled={busy}>
      <label>
        {t("automation.fields.claim")}
        <RequiredChoice
          name="claim_id"
          prompt={t("automation.chooseClaim")}
          value={choices.has(claimId) ? claimId : ""}
          onChange={(event) => setClaimId(event.currentTarget.value)}
        >
          {[...choices.values()].map((entry) => (
            <option key={entry.claim_id} value={entry.claim_id}>
              {entry.title || t("sidebar.untitled")}
            </option>
          ))}
        </RequiredChoice>
      </label>
      {statement &&
        (statement.length > 180 || statement.includes("\n") ? (
          <details className="automation-editor-statement" key={claimId}>
            <summary>{t("automation.editor.statement")}</summary>
            <p>{statement}</p>
          </details>
        ) : (
          <p className="automation-editor-statement">{statement}</p>
        ))}
      <label>
        {t("automation.fields.what")}
        <RequiredChoice
          name="template"
          prompt={t("automation.chooseTemplate")}
          value={action}
          aria-invalid={Boolean(reason)}
          aria-describedby={reason ? id + "reason" : undefined}
          onChange={(event) => {
            setAction(event.currentTarget.value as AutomationDraft["template"]);
            setValues({ priority: values.priority, ...proofFields() });
          }}
        >
          {actions.map((value) => (
            <option key={value} value={value}>
              {t(`automation.templates.${value}.name`)}
            </option>
          ))}
        </RequiredChoice>
      </label>
      {reason && (
        <p className="automation-editor-error" role="status" id={id + "reason"}>
          {t(reason)}
        </p>
      )}
      {action && !reason && (
        <div className="automation-editor-scope">
          <p>{t(`automation.templates.${action}.when`)}</p>
          <p>{t(action === "lean-reuse" ? "automation.editor.frozenLean" : "automation.editor.frozen")}</p>
        </div>
      )}
      <div className="automation-editor-fields">
        {numberField("priority")}
        {action === "proof" && (
          <>
            {numberField("max_rounds")}
            {numberField("proof_max_attempts")}
            {numberField("proof_timeout_seconds")}
          </>
        )}
      </div>
      {action === "proof" && (
        <div className="automation-editor-budget" role="status">
          <strong>{t("automation.fields.budget")}</strong>
          {seconds && <span>{t("automation.editor.budget", { rounds, attempts, timeout, seconds })}</span>}
        </div>
      )}
    </fieldset>
  );
}
