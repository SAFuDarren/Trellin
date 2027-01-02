import { Button } from "../ui/Button";
import { useEffect, useRef, useState, type ReactElement } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api, ApiError } from "../api/client";
import { useIntakeGrants } from "../api/intakeGrants";
import { useLocalTextModels } from "../api/localModels";
import type { InboxItem } from "../api/sections";
import { reviewItemKindLabel } from "../shell/reviewItems";
import { openInDestinationLabel } from "../shell/spaces";
import { formatShortcut } from "../shortcuts";
import { domainName } from "../workbench/domains";
import { errorText } from "../workbench/errorText";
import { timeText } from "../workbench/text";
import { ReviewSigner } from "./project/ReviewFields";
import { formalText, rememberReviewer, savedReviewer } from "./project/review";
import { Empty, PageHead } from "./SectionLayout";
import "../styles/intake-review.css";

// #340: confirm a starting research scope in the workbench, whether the draft came from the
// workbench, the command line, an Agent or a frozen target.

type Formal = Record<string, unknown> | null;
type IntakeItem = {
  id: string;
  kind: string;
  natural: string;
  formal: Formal;
  question?: string;
  status: string;
  requires_decision: boolean;
  matched_item?: { version: number; natural: string; formal: Formal; stale: boolean };
};
type DefinitionOption = { id: string; declaration: string };
type FidelityRequest =
  | {
      id: string;
      sha256: string;
      item_id: string;
      model: string;
      definition_ids: string[];
    }
  | {
      id: string;
      sha256: string;
      item_id: string;
      connection_id: string;
      definition_ids: string[];
    };
type FidelitySuggestion = {
  id: string;
  sha256: string;
  item_id: string;
  model: string;
  connection_id?: string;
  definition_ids: string[];
  kind: "suggestion";
  source_quote: string;
  read_back: { premises: string[]; quantifiers: string[]; definitions: string[]; conclusion: string };
  comparison: {
    status: "difference_found" | "no_difference_found" | "uncertain";
    reason: string;
    findings: { category: "assumptions" | "quantifiers" | "definitions" | "conclusion"; description: string }[];
  };
};
export type IntakeDetail = {
  id: string;
  sha256: string;
  title: string;
  domain: string;
  objective: string;
  sensitivity: string;
  status: "pending" | "confirmed" | "superseded" | "stale";
  claim_id: string | null;
  target: { statement: string; formal: Formal } | null;
  items: IntakeItem[];
  outstanding_count: number;
  reused_count: number;
  source_fidelity?: { max_definitions: number; items: Record<string, DefinitionOption[]> };
};
type Choice = "accept" | "omit";
type Decision = { action: Choice; reason: string; formal?: { lean: { proposition: string } } };

/** The workbench reports intake failures as fixed keys, such as `intakeReview.stale`. */
function errorKey(error: unknown): string {
  if (error instanceof ApiError) return error.code ?? error.message;
  return error instanceof Error ? error.message : String(error);
}

type IntakeReviewProps = {
  session: string;
  item: InboxItem;
  signer?: string;
  onOpen: (claimId: string) => void;
  onDecided: (message: string) => void;
};

export function IntakeReview({ session, item, signer, onOpen, onDecided }: IntakeReviewProps) {
  const { t, i18n } = useTranslation();
  const detail = useQuery({
    queryKey: ["intake-review", session, item.item_id],
    queryFn: ({ signal }) =>
      api<IntakeDetail>(session, "/api/intake-review?intake=" + encodeURIComponent(item.item_id), { signal }),
    retry: false,
  });
  const intake = detail.data;
  const title = intake?.title || (typeof item.detail?.title === "string" ? item.detail.title : "");
  const head = (
    <PageHead
      title={title || reviewItemKindLabel(t, item)}
      note={`${reviewItemKindLabel(t, item)} · ${timeText(i18n.language, item.waiting_since, true)}`}
      actions={
        intake?.claim_id ? (
          <Button unstyled type="button" className="button" onClick={() => onOpen(intake.claim_id!)}>
            {openInDestinationLabel(t, "map")}
          </Button>
        ) : undefined
      }
    />
  );
  if (detail.isPending)
    return (
      <>
        {head}
        <Empty>{t("common.loading")}</Empty>
      </>
    );
  if (!intake)
    return (
      <>
        {head}
        <Empty>{errorText(t, detail.error, "errors.intakeReview.unavailable")}</Empty>
      </>
    );

  return (
    <IntakeReviewBody
      key={JSON.stringify([session, intake.id, intake.sha256])}
      session={session}
      signer={signer}
      intake={intake}
      head={head}
      detailCurrent={!detail.isError}
      onDecided={onDecided}
    />
  );
}

function IntakeReviewBody({
  session,
  signer,
  intake,
  head,
  detailCurrent,
  onDecided,
}: Pick<IntakeReviewProps, "session" | "signer" | "onDecided"> & {
  intake: IntakeDetail;
  head: ReactElement;
  detailCurrent: boolean;
}) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [lean, setLean] = useState<Record<string, string>>({});
  const [reviewer, setReviewer] = useState(() => (signer ? "" : savedReviewer()));
  const [reason, setReason] = useState("");
  const [state, setState] = useState<{ sending?: boolean; message?: string; error?: boolean }>({});
  const [suggestions, setSuggestions] = useState<Partial<Record<string, FidelitySuggestion>>>({});
  const sending = useRef(false);

  const outstanding = intake.items.filter((entry) => entry.requires_decision);
  const reused = intake.items.filter((entry) => !entry.requires_decision);
  const open = intake.status === "pending";
  const fidelity = open && detailCurrent ? intake.source_fidelity : undefined;
  const suggestionFor = (id: string) => (fidelity?.items[id] ? suggestions[id] : undefined);
  const hasFindings = (id: string) => Boolean(suggestionFor(id)?.comparison.findings.length);
  outstanding.sort((left, right) => Number(hasFindings(right.id)) - Number(hasFindings(left.id)));
  const reload = () => void queries.invalidateQueries({ queryKey: ["intake-review", session, intake.id] });

  const confirm = async () => {
    if (sending.current) return;
    const rationale = reason.trim();
    const actor = signer ?? reviewer.trim();
    if (outstanding.some((entry) => !choices[entry.id])) {
      setState({ message: t("intakeReview.needDecisions"), error: true });
      return;
    }
    const missingLean = outstanding.find(
      (entry) => choices[entry.id] === "accept" && !entry.formal && !lean[entry.id]?.trim(),
    );
    if (missingLean) {
      setState({ message: t("intakeReview.needLean"), error: true });
      return;
    }
    if (!rationale || !actor) {
      setState({ message: t(signer ? "review.needReason" : "review.needNameAndReason"), error: true });
      return;
    }
    const decisions: Record<string, Decision> = {};
    for (const entry of outstanding) {
      const action = choices[entry.id]!;
      const supplied = lean[entry.id]?.trim();
      decisions[entry.id] = {
        action,
        reason: rationale,
        ...(action === "accept" && !entry.formal && supplied ? { formal: { lean: { proposition: supplied } } } : {}),
      };
    }
    sending.current = true;
    setState({ sending: true });
    try {
      if (!signer) rememberReviewer(actor);
      await api(session, "/api/intake-review/confirm", {
        data: { id: intake.id, sha256: intake.sha256, decisions, reason: rationale, ...(signer ? {} : { actor }) },
      });
      setState({});
      onDecided(t("intakeReview.confirmed"));
      for (const key of ["inbox", "claims", "atlas", "project-canvas-claims", "intake-review", "decision-records"])
        void queries.invalidateQueries({ queryKey: [key] });
    } catch (error) {
      setState({ message: errorText(t, error, "errors.intakeReview.unavailable"), error: true });
      if (errorKey(error) === "intakeReview.stale") reload();
    } finally {
      sending.current = false;
    }
  };

  return (
    <>
      {head}
      <div className="page-body intake-review">
        <p className="page-note">{t("intakeReview.explain")}</p>
        <dl className="facts">
          <dt>{t("intakeReview.domain")}</dt>
          <dd>{domainName(t, intake.domain)}</dd>
          <dt>{t("intakeReview.objective")}</dt>
          <dd>{intake.objective}</dd>
          <dt>{t("intakeReview.sensitivity")}</dt>
          <dd>{t(`goalReview.sensitivity.${intake.sensitivity}`, { defaultValue: intake.sensitivity })}</dd>
        </dl>
        {intake.target && (
          <section className="intake-target" aria-label={t("intakeReview.target")}>
            <h3>{t("intakeReview.target")}</h3>
            <p className="math">{intake.target.statement}</p>
            {intake.target.formal && <pre className="code-block">{formalText(intake.target.formal)}</pre>}
          </section>
        )}
        {!open && (
          <p className="intake-closed" role="status">
            {t(`intakeReview.closed.${intake.status}`)}
          </p>
        )}
        {outstanding.length > 0 && (
          <section aria-label={t("intakeReview.toDecide", { count: outstanding.length })}>
            <h3>{t("intakeReview.toDecide", { count: outstanding.length })}</h3>
            <ol className="intake-items">
              {outstanding.map((entry, index) => {
                const statement = formalText(entry.formal);
                const definitionOptions = fidelity?.items[entry.id];
                const suggestion = suggestionFor(entry.id);
                const label = t("intakeReview.itemLabel", {
                  index: index + 1,
                  kind: t(`projectEntry.intake.kinds.${entry.kind}`, { defaultValue: entry.kind }),
                });
                return (
                  <li key={entry.id} className="intake-item" data-choice={choices[entry.id] ?? ""}>
                    <header>
                      <strong>{label}</strong>
                      <span className="intake-status" data-status={entry.status}>
                        {t(`intakeReview.status.${entry.status}`, { defaultValue: "" })}
                      </span>
                    </header>
                    {suggestion && <strong>{t("intakeFidelity.source")}</strong>}
                    <blockquote className="math">{suggestion?.source_quote ?? entry.natural}</blockquote>
                    {entry.question && <p className="intake-question">{entry.question}</p>}
                    {statement && <pre className="code-block">{statement}</pre>}
                    {fidelity && definitionOptions && (
                      <SourceFidelity
                        key={JSON.stringify(definitionOptions)}
                        session={session}
                        id={intake.id}
                        sha256={intake.sha256}
                        itemId={entry.id}
                        sensitivity={intake.sensitivity}
                        options={definitionOptions}
                        draftItems={intake.items}
                        maximum={fidelity.max_definitions}
                        suggestion={suggestion}
                        onSuggestion={(next) => setSuggestions((current) => ({ ...current, [entry.id]: next }))}
                        onStale={() => {
                          setSuggestions({});
                          reload();
                        }}
                      />
                    )}
                    {open && (
                      <>
                        <fieldset className="evidence-decision-choice" disabled={state.sending}>
                          <legend className="sr-only">{t("intakeReview.decisionFor", { item: label })}</legend>
                          {(["accept", "omit"] as const).map((action) => (
                            <label key={action}>
                              <input
                                type="radio"
                                name={`intake-${entry.id}`}
                                value={action}
                                checked={choices[entry.id] === action}
                                onChange={() => setChoices({ ...choices, [entry.id]: action })}
                              />
                              {t(`intakeReview.${action}`)}
                            </label>
                          ))}
                        </fieldset>
                        {!entry.formal && choices[entry.id] === "accept" && (
                          <label className="intake-lean">
                            {t("intakeReview.leanFor", { item: label })}
                            <textarea
                              rows={2}
                              maxLength={4000}
                              value={lean[entry.id] ?? ""}
                              onChange={(event) => setLean({ ...lean, [entry.id]: event.target.value })}
                            />
                          </label>
                        )}
                      </>
                    )}
                  </li>
                );
              })}
            </ol>
          </section>
        )}
        {reused.length > 0 && (
          <details className="intake-reused">
            <summary>{t("intakeReview.reused", { count: reused.length })}</summary>
            <ul>
              {reused.map((entry) => (
                <li key={entry.id}>
                  <span>{entry.natural}</span>
                  <small>
                    {[
                      t(`projectEntry.intake.kinds.${entry.kind}`, { defaultValue: entry.kind }),
                      entry.matched_item && t("intakeReview.version", { version: entry.matched_item.version }),
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </small>
                  {entry.matched_item?.stale && <em className="intake-stale">{t("intakeReview.changed")}</em>}
                </li>
              ))}
            </ul>
          </details>
        )}
        {open && (
          <form
            className="decision"
            onSubmit={(event) => {
              event.preventDefault();
              void confirm();
            }}
            onKeyDown={(event) => {
              if (event.key !== "Enter" || (!event.metaKey && !event.ctrlKey) || event.nativeEvent.isComposing) return;
              event.preventDefault();
              if (!event.repeat) event.currentTarget.requestSubmit();
            }}
          >
            {signer ? (
              <ReviewSigner name={signer} />
            ) : (
              <>
                <label className="field-label" htmlFor={`intake-reviewer-${intake.id}`}>
                  {t("review.reviewer")}
                </label>
                <input
                  id={`intake-reviewer-${intake.id}`}
                  className="reviewer"
                  value={reviewer}
                  maxLength={120}
                  onChange={(event) => setReviewer(event.target.value)}
                />
              </>
            )}
            <label className="field-label" htmlFor={`intake-reason-${intake.id}`}>
              {t("review.reason")}
            </label>
            <textarea
              id={`intake-reason-${intake.id}`}
              rows={3}
              maxLength={2000}
              value={reason}
              placeholder={t("intakeReview.reasonHint")}
              onChange={(event) => setReason(event.target.value)}
            />
            <div className="row">
              <Button
                unstyled
                type="submit"
                className="button primary"
                aria-keyshortcuts="Meta+Enter Control+Enter"
                disabled={state.sending}
              >
                {t("intakeReview.submit")}
              </Button>
              <kbd>{formatShortcut("Primary+Enter")}</kbd>
              {state.message && (
                <span className="status" role="status" data-error={String(Boolean(state.error))}>
                  {state.message}
                </span>
              )}
            </div>
          </form>
        )}
      </div>
    </>
  );
}

function SourceFidelity({
  session,
  id,
  sha256,
  itemId,
  sensitivity,
  options,
  draftItems,
  maximum,
  suggestion,
  onSuggestion,
  onStale,
}: {
  session: string;
  id: string;
  sha256: string;
  itemId: string;
  sensitivity: string;
  options: DefinitionOption[];
  draftItems: IntakeItem[];
  maximum: number;
  suggestion?: FidelitySuggestion;
  onSuggestion: (result?: FidelitySuggestion) => void;
  onStale: () => void;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const allowCloud = sensitivity === "public";
  const models = useLocalTextModels(session, expanded);
  const grants = useIntakeGrants(session, expanded && allowCloud);
  const localChoices = (models.data?.models ?? []).map((name) => ({
    key: `local:${name}`,
    label: name,
    kind: "local" as const,
    model: name,
  }));
  const cloudChoices = allowCloud
    ? (grants.data?.grants ?? []).map((grant) => ({
        key: `cloud:${grant.connection_id}`,
        label: `${t(`team.providers.${grant.provider}`, { defaultValue: grant.provider })} · ${grant.model}`,
        kind: "cloud" as const,
        connectionId: grant.connection_id,
        model: grant.model,
      }))
    : [];
  const allChoices = [...localChoices, ...cloudChoices];
  const [selected, setSelected] = useState("");
  const [definitions, setDefinitions] = useState<string[]>([]);
  const [checking, setChecking] = useState(false);
  const [failure, setFailure] = useState("");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  const chosen = allChoices.find((entry) => entry.key === selected) ?? allChoices[0];
  const loadingChoices = models.isFetching || (allowCloud && grants.isFetching);
  const changeSelection = () => {
    setFailure("");
    onSuggestion();
  };
  const run = async () => {
    if (!chosen || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setChecking(true);
    changeSelection();
    const definitionIds = options.map((option) => option.id).filter((definition) => definitions.includes(definition));
    const data: FidelityRequest =
      chosen.kind === "cloud"
        ? { id, sha256, item_id: itemId, connection_id: chosen.connectionId, definition_ids: definitionIds }
        : { id, sha256, item_id: itemId, model: chosen.model, definition_ids: definitionIds };
    try {
      const response = await api<FidelitySuggestion>(session, "/api/intake-review/fidelity", {
        data,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      const matchesTarget =
        chosen.kind === "cloud" ? response.connection_id === chosen.connectionId : response.model === chosen.model;
      if (
        !response ||
        response.kind !== "suggestion" ||
        response.id !== id ||
        response.sha256 !== sha256 ||
        response.item_id !== itemId ||
        !matchesTarget ||
        JSON.stringify(response.definition_ids) !== JSON.stringify(definitionIds)
      )
        throw new Error("intakeFidelity.stale");
      onSuggestion(response);
    } catch (error) {
      if (controller.signal.aborted) return;
      const key = errorKey(error);
      setFailure(key.startsWith("intakeFidelity.") ? key.slice("intakeFidelity.".length) : "unavailable");
      if (key === "intakeFidelity.stale" || key === "intakeFidelity.missing") onStale();
      if (key === "intakeFidelity.model_unavailable") void models.refetch();
      if (key === "intakeFidelity.authorization_required" && allowCloud) void grants.refetch();
    } finally {
      if (!controller.signal.aborted) {
        active.current = null;
        setChecking(false);
      }
    }
  };

  return (
    <details className="intake-fidelity" onToggle={(event) => setExpanded(event.currentTarget.open)}>
      <summary>{t("intakeFidelity.title")}</summary>
      <div className="intake-fidelity-body">
        {suggestion && <FidelityResults suggestion={suggestion} />}
        {loadingChoices && !chosen && <p role="status">{t("common.loading")}</p>}
        {expanded && !loadingChoices && !chosen && (
          <div className="intake-fidelity-controls">
            <p role="status">{t("intakeFidelity.noModels")}</p>
            <Button unstyled type="button" className="button" onClick={() => void models.refetch()}>
              {t("intakeFidelity.refresh")}
            </Button>
          </div>
        )}
        {chosen && (
          <div className="intake-fidelity-controls">
            <label>
              {t(allowCloud ? "intakeFidelity.authorizedModel" : "intakeFidelity.model")}
              {/* trellin-native: Compact model choice inside the intake review row with native keyboard type-ahead and label association. */}
              <select
                value={chosen.key}
                disabled={checking}
                onChange={(event) => {
                  setSelected(event.target.value);
                  changeSelection();
                }}
              >
                {allChoices.map((entry) => (
                  <option value={entry.key} key={entry.key}>
                    {entry.label}
                  </option>
                ))}
              </select>
            </label>
            {options.length > 0 && (
              <fieldset disabled={checking}>
                <legend>{t("intakeFidelity.definitions", { count: maximum })}</legend>
                {options.map(({ id: definition, declaration }) => {
                  const included = definitions.includes(definition);
                  return (
                    <label key={definition}>
                      <input
                        type="checkbox"
                        checked={included}
                        disabled={!included && definitions.length >= maximum}
                        onChange={() => {
                          setDefinitions(
                            included ? definitions.filter((id) => id !== definition) : [...definitions, definition],
                          );
                          changeSelection();
                        }}
                      />
                      <span>
                        <code>{declaration}</code>
                        <code className="intake-fidelity-definition">
                          {formalText(draftItems.find(({ id }) => id === definition)?.formal ?? null)}
                        </code>
                      </span>
                    </label>
                  );
                })}
              </fieldset>
            )}
            <Button unstyled type="button" className="button" disabled={checking} onClick={() => void run()}>
              {t(chosen.kind === "cloud" ? "intakeFidelity.runCloud" : "intakeFidelity.run")}
            </Button>
          </div>
        )}
        {checking && <p role="status">{t("intakeFidelity.running")}</p>}
        {failure && (
          <p role="alert">
            {t(`intakeFidelity.errors.${failure}`, { defaultValue: t("intakeFidelity.errors.unavailable") })}
          </p>
        )}
      </div>
    </details>
  );
}

function FidelityResults({ suggestion }: { suggestion: FidelitySuggestion }) {
  const { t } = useTranslation();
  const { comparison, read_back } = suggestion;
  return (
    <div className="intake-fidelity-results">
      <p>{t("intakeFidelity.suggestion", { model: suggestion.model })}</p>
      <div className="intake-fidelity-comparison" data-findings={comparison.findings.length > 0}>
        <h4>{t(`intakeFidelity.comparison.${comparison.status}`)}</h4>
        <p>{comparison.reason}</p>
        {comparison.findings.length > 0 && (
          <ul>
            {comparison.findings.map(({ category, description }, index) => (
              <li key={index}>
                <strong>{t(`intakeFidelity.categories.${category}`)}</strong>
                <p>{description}</p>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <h4>{t("intakeFidelity.readBack")}</h4>
        <dl>
          {(["premises", "quantifiers", "definitions", "conclusion"] as const).map((part) => {
            const content = read_back[part];
            return (
              <div key={part}>
                <dt>{t(`intakeFidelity.readBackParts.${part}`)}</dt>
                <dd>
                  {typeof content === "string" ? (
                    content
                  ) : content.length > 0 ? (
                    <ul>
                      {content.map((text, index) => (
                        <li key={index}>{text}</li>
                      ))}
                    </ul>
                  ) : (
                    t("intakeFidelity.none")
                  )}
                </dd>
              </div>
            );
          })}
        </dl>
      </div>
    </div>
  );
}
