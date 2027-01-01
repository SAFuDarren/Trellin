import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ApiError, api } from "../../api/client";
import { LeanStatementBlock } from "../LeanStatementBlock";
import { Button } from "../../ui/Button";

export type LemmaPlanScope = {
  claimId: string;
  title: string;
  statementId: string;
  version: number;
  checksum: string;
  statement: string;
};

type ProofMethod = "rfl" | "decide" | "trivial" | "custom";

type LemmaStep = {
  id: number;
  name: string;
  proposition: string;
  method: ProofMethod;
  customProof: string;
};

const MAX_STEPS = 16;

function emptyStep(id: number): LemmaStep {
  return { id, name: "", proposition: "", method: "rfl", customProof: "" };
}

function buildPlanFromSteps(steps: LemmaStep[]): { format_version: 1; nodes: unknown[] } | null {
  if (!steps.length || steps.length > MAX_STEPS) return null;
  const nodes: { name: string; proposition: string; proof: Record<string, unknown> }[] = [];
  for (const step of steps) {
    const name = step.name.trim();
    const proposition = step.proposition.trim();
    if (!name || !proposition) return null;
    let proof: Record<string, unknown>;
    if (step.method === "custom") {
      try {
        const parsed = JSON.parse(step.customProof);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
        proof = parsed as Record<string, unknown>;
      } catch {
        return null;
      }
    } else {
      proof = { [step.method]: true };
    }
    nodes.push({ name, proposition, proof });
  }
  return { format_version: 1, nodes };
}

export function LemmaPlanPane({ session, scope }: { session: string; scope: LemmaPlanScope }) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const [nextId, setNextId] = useState(2);
  const [steps, setSteps] = useState<LemmaStep[]>(() => [emptyStep(1)]);
  const [draft, setDraft] = useState("");
  const [inputError, setInputError] = useState(false);

  const verification = useMutation({
    mutationFn: (plan: unknown) =>
      api<{ verified: number }>(session, "/api/lemma-plans", {
        data: { claim_id: scope.claimId, statement_id: scope.statementId, statement_sha256: scope.checksum, plan },
      }),
    onSuccess: () => {
      setDraft("");
      setSteps([emptyStep(nextId)]);
      setNextId((value) => value + 1);
    },
    onSettled: () => {
      void queries.invalidateQueries({ queryKey: ["graph", scope.claimId] });
      void queries.invalidateQueries({ queryKey: ["atlas"] });
    },
  });
  const error = verification.error instanceof ApiError ? verification.error.message : "lemmaPlan.unavailable";
  const usingJson = draft.trim().length > 0;
  const canSubmit =
    !verification.isPending &&
    (usingJson ||
      steps.every(
        (step) =>
          step.name.trim().length > 0 &&
          step.proposition.trim().length > 0 &&
          (step.method !== "custom" || step.customProof.trim().length > 0),
      ));

  function updateStep(id: number, patch: Partial<LemmaStep>) {
    setSteps((current) => current.map((step) => (step.id === id ? { ...step, ...patch } : step)));
    setInputError(false);
    verification.reset();
  }

  return (
    <form
      className="project-entry-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (verification.isPending) return;
        if (usingJson) {
          try {
            verification.mutate(JSON.parse(draft));
          } catch {
            verification.reset();
            setInputError(true);
          }
          return;
        }
        const plan = buildPlanFromSteps(steps);
        if (!plan) {
          verification.reset();
          setInputError(true);
          return;
        }
        verification.mutate(plan);
      }}
    >
      <div className="project-entry-item">
        <strong>{scope.title}</strong>
        <span className="project-entry-note">{t("lemmaPlan.destination", { version: scope.version })}</span>
        <LeanStatementBlock text={scope.statement} className="project-entry-lean lemma-plan-statement" />
      </div>

      {!usingJson && (
        <div className="project-entry-item">
          {steps.map((step, index) => (
            <div key={step.id} className="project-entry-item">
              <div className="project-entry-buttons">
                <strong>{t("lemmaPlan.stepHeading", { index: index + 1 })}</strong>
                {steps.length > 1 && (
                  <Button
                    unstyled
                    type="button"
                    className="button"
                    disabled={verification.isPending}
                    onClick={() => setSteps((current) => current.filter((item) => item.id !== step.id))}
                  >
                    {t("lemmaPlan.removeStep")}
                  </Button>
                )}
              </div>
              <label>
                {t("lemmaPlan.stepName")}
                <input
                  type="text"
                  maxLength={120}
                  placeholder="helper_step"
                  disabled={verification.isPending}
                  value={step.name}
                  onChange={(event) => updateStep(step.id, { name: event.target.value })}
                />
              </label>
              <label>
                {t("lemmaPlan.stepProposition")}
                <input
                  type="text"
                  className="project-entry-lean"
                  maxLength={4000}
                  spellCheck={false}
                  placeholder="∀ n : Nat, 0 + n = n"
                  disabled={verification.isPending}
                  value={step.proposition}
                  onChange={(event) => updateStep(step.id, { proposition: event.target.value })}
                />
              </label>
              <label>
                {t("lemmaPlan.stepMethod")}
                {/* trellin-native: Fixed proof-method enum inside the lemma plan form with native keyboard type-ahead. */}
                <select
                  disabled={verification.isPending}
                  value={step.method}
                  onChange={(event) => updateStep(step.id, { method: event.target.value as ProofMethod })}
                >
                  <option value="rfl">{t("lemmaPlan.methods.rfl")}</option>
                  <option value="decide">{t("lemmaPlan.methods.decide")}</option>
                  <option value="trivial">{t("lemmaPlan.methods.trivial")}</option>
                  <option value="custom">{t("lemmaPlan.methods.custom")}</option>
                </select>
              </label>
              {step.method === "custom" && (
                <label>
                  {t("lemmaPlan.stepCustomProof")}
                  <input
                    type="text"
                    className="project-entry-lean"
                    maxLength={8000}
                    spellCheck={false}
                    placeholder='{"intro": {"count": 1, "body": {"use": 0}}}'
                    disabled={verification.isPending}
                    value={step.customProof}
                    onChange={(event) => updateStep(step.id, { customProof: event.target.value })}
                  />
                </label>
              )}
            </div>
          ))}
          {steps.length < MAX_STEPS && (
            <div className="project-entry-buttons">
              <Button
                unstyled
                type="button"
                className="button"
                disabled={verification.isPending}
                onClick={() => {
                  setSteps((current) => [...current, emptyStep(nextId)]);
                  setNextId((value) => value + 1);
                }}
              >
                {t("lemmaPlan.addStep")}
              </Button>
            </div>
          )}
        </div>
      )}

      <details>
        <summary>{t("lemmaPlan.advancedJson")}</summary>
        <label>
          {t("lemmaPlan.input")}
          <textarea
            className="project-entry-lean"
            rows={7}
            maxLength={64_000}
            spellCheck={false}
            disabled={verification.isPending}
            value={draft}
            onChange={(event) => {
              setDraft(event.target.value);
              setInputError(false);
              verification.reset();
            }}
          />
        </label>
      </details>

      <p className="project-entry-note">{t("lemmaPlan.hint")}</p>
      <div className="project-entry-buttons">
        <Button unstyled className="button primary" disabled={!canSubmit} type="submit">
          {t("lemmaPlan.verify")}
        </Button>
      </div>
      {verification.isPending && <p role="status">{t("lemmaPlan.checking")}</p>}
      {verification.data && (
        <p role="status" className="project-entry-status">
          {t("lemmaPlan.verified", { count: verification.data.verified })}
        </p>
      )}
      {(inputError || verification.isError) && (
        <p role="alert" className="project-entry-status">
          {inputError ? t("lemmaPlan.invalid") : t(error, { defaultValue: t("lemmaPlan.unavailable") })}
        </p>
      )}
    </form>
  );
}
