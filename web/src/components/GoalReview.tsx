import { Button } from "../ui/Button";
import { Fragment, useEffect, useId, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api, ApiError } from "../api/client";
import { useFallbackInterval } from "../api/liveUpdates";
import { useLibrary } from "../api/sections";
import { workspaceId as isUuid } from "../api/workspaceEvents";
import { destinationHref, openInDestinationLabel } from "../shell/spaces";
import { domainName } from "../workbench/domains";
import { kindText, statusText } from "../workbench/text";
import { Empty, PageHead } from "./SectionLayout";
import { TechnicalDetails } from "./TechnicalDetails";

type Basis = {
  id: string;
  version: number;
  sha256: string;
  kind: string;
  wording: string;
  formal: Record<string, unknown>;
  source?: unknown;
  stale: boolean;
};

type Candidate = {
  id: string;
  sha256: string;
  wording: string;
  formal: Record<string, unknown>;
  provenance_kind: string;
};

type Goal = {
  goal_id: string;
  title: string;
  objective: string;
  domain: string;
  sensitivity: "public" | "restricted";
  frame_sha256: string;
  status: "ready" | "stale" | "blocked" | "selected";
  claim_id: string | null;
  selected_candidate_id?: string | null;
  basis: Basis[];
  discussion: {
    state: "none" | "available" | "unavailable";
    alternatives: { wording: string; reason: string; basis_ids: string[] }[];
  };
  candidates: Candidate[];
};

type Decision = {
  goal_id: string;
  frame_sha256: string;
  candidate_id: string;
  candidate_sha256: string;
  reason: string;
};

const errors = new Set(["invalid", "missing", "stale", "identity", "unavailable"]);

function errorKey(error: unknown) {
  const code = error instanceof ApiError ? (error.code ?? error.message) : "";
  const suffix = code.startsWith("goalReview.") ? code.slice("goalReview.".length) : "";
  return errors.has(suffix) ? suffix : "failed";
}

function record(value: unknown): Record<string, unknown> | null {
  if (value && typeof value === "object" && !Array.isArray(value)) return value as Record<string, unknown>;
  return null;
}

function hasLean(candidate: Candidate) {
  const proposition = record(candidate.formal.lean)?.proposition;
  return typeof proposition === "string" && Boolean(proposition.trim());
}

function parameterText(parameters: unknown) {
  if (typeof parameters === "string") return parameters;
  if (!Array.isArray(parameters)) return null;
  const lines: string[] = [];
  for (const parameter of parameters) {
    const item = record(parameter);
    if (typeof item?.name !== "string" || typeof item.type !== "string" || Object.keys(item).length !== 2) return null;
    lines.push(`${item.name} : ${item.type}`);
  }
  return lines.join("\n");
}

function Formal({ value }: { value: Record<string, unknown> }) {
  const { t } = useTranslation();
  const { lean, formula, ...other } = value;
  const { proposition, parameters, ...fields } = record(lean) ?? {};
  const statement = typeof lean === "string" ? lean : proposition;
  const declarations = parameterText(parameters);
  const more =
    Object.keys(other).length > 0 ||
    Object.keys(fields).length > 0 ||
    (lean !== undefined && typeof statement !== "string") ||
    (formula !== undefined && typeof formula !== "string") ||
    (parameters !== undefined && declarations === null);
  return (
    <>
      {typeof statement === "string" && <pre className="code-block">{statement}</pre>}
      {declarations && (
        <div className="stack">
          <p className="field-label">{t("detail.parameters")}</p>
          <pre className="code-block">{declarations}</pre>
        </div>
      )}
      {typeof formula === "string" && <pre className="code-block">{formula}</pre>}
      {more && (
        <TechnicalDetails summary={t("reviewContent.formal")}>
          <pre className="code-block">{JSON.stringify(value, null, 2)}</pre>
        </TechnicalDetails>
      )}
    </>
  );
}

const sourceLabels = {
  title: "reviewContent.sourceTitle",
  reference: "reviewContent.sourceReference",
  location: "reviewContent.sourceLocation",
  file: "reviewContent.sourceFile",
  page: "reviewContent.sourcePage",
  quote: "reviewContent.sourceQuote",
  note: "reviewContent.sourceNote",
};

function readableText(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const text = value.trim().toLowerCase();
  return Boolean(text) && !isUuid(text) && !/^(?:sha256:)?[a-f0-9]{64}$/.test(text);
}

function Source({ value }: { value: unknown }) {
  const { t } = useTranslation();
  if (readableText(value)) return <p>{value}</p>;
  const source = record(value);
  const human = source?.kind === "human_entry";
  const entries = Object.entries(sourceLabels).flatMap(([key, label]) => {
    const field = source?.[key];
    return typeof field === "number" || readableText(field) ? [{ label, field }] : [];
  });
  return (
    <>
      {human && <p>{t("goalReview.provenance.human")}</p>}
      {entries.length > 0 && (
        <dl className="facts">
          {entries.map(({ label, field }) => (
            <Fragment key={label}>
              <dt>{t(label)}</dt>
              <dd>{field}</dd>
            </Fragment>
          ))}
        </dl>
      )}
      {(!source || Object.keys(source).length > entries.length + Number(human)) && (
        <TechnicalDetails summary={t("reviewContent.source")}>
          <pre className="code-block">{JSON.stringify(value, null, 2)}</pre>
        </TechnicalDetails>
      )}
    </>
  );
}

type RelatedMatch = {
  kind: "source" | "claim" | "basis" | "failure";
  id: string;
  claim_id: string | null;
  exact_key: string | null;
  title: string | null;
  state: string;
};

type RelatedSearch =
  | { state: "pending" }
  | { state: "failed"; message: string }
  | { state: "complete"; matches: RelatedMatch[] };

const RELATED_QUERY_LIMIT = 300;

function RelatedWork({
  session,
  goalId,
  onOpen,
}: {
  session: string;
  goalId: string;
  onOpen: (claimId: string) => void;
}) {
  const { t } = useTranslation();
  const inputId = useId();
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<RelatedSearch | null>(null);
  const active = useRef<AbortController | null>(null);
  const matches = result?.state === "complete" ? result.matches : [];
  const hasBasis = matches.some((match) => match.kind === "basis");
  const library = useLibrary(session, hasBasis);
  const listedBasis = new Set(library.data?.items.map((item) => item.id));
  const pending = result?.state === "pending";
  const value = query.trim();

  useEffect(() => () => active.current?.abort(), []);

  async function search(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!value || query.length > RELATED_QUERY_LIMIT || active.current) return;
    const request = new AbortController();
    active.current = request;
    setResult({ state: "pending" });
    try {
      const { matches } = await api<{ matches: RelatedMatch[] }>(session, "/api/goal-review/related", {
        data: { goal_id: goalId, query: value },
        signal: request.signal,
      });
      if (!request.signal.aborted) setResult({ state: "complete", matches });
    } catch (error) {
      if (!request.signal.aborted) {
        const problem = errorKey(error);
        const message = ["missing", "identity", "unavailable"].includes(problem)
          ? `goalReview.errors.${problem}`
          : "goalReview.related.failed";
        setResult({ state: "failed", message });
      }
    } finally {
      active.current = null;
    }
  }

  return (
    <section className="block" aria-labelledby={inputId + "-heading"}>
      <h3 id={inputId + "-heading"}>{t("goalReview.related.title")}</h3>
      <p id={inputId + "-help"} className="inline-note">
        {t("goalReview.related.help")}
      </p>
      <form className="decision" onSubmit={(event) => void search(event)}>
        <label className="field-label" htmlFor={inputId}>
          {t("goalReview.related.query")}
        </label>
        <div className="row">
          <input
            id={inputId}
            type="search"
            value={query}
            maxLength={RELATED_QUERY_LIMIT}
            autoComplete="off"
            required
            disabled={pending}
            aria-describedby={inputId + "-help"}
            onChange={(event) => {
              setQuery(event.target.value);
              setResult(null);
            }}
          />
          <Button unstyled className="button" type="submit" disabled={!value || pending}>
            {t("goalReview.related.search")}
          </Button>
        </div>
      </form>
      {pending && (
        <p role="status" className="inline-note">
          {t("goalReview.related.searching")}
        </p>
      )}
      {result?.state === "failed" && (
        <p role="alert" className="status" data-error="true">
          {t(result.message)}
        </p>
      )}
      {result?.state === "complete" && !matches.length && (
        <p role="status" className="inline-note">
          {t("goalReview.related.empty")}
        </p>
      )}
      {matches.length > 0 && (
        <ol className="goal-review-list" aria-label={t("goalReview.related.results")}>
          {matches.map((match, index) => (
            <li className="stack" key={match.kind + "/" + match.id}>
              <strong>
                {readableText(match.title) ? match.title.trim() : t("reviewContent.untitled", { number: index + 1 })}
              </strong>
              <dl className="facts">
                <dt>{t("goalReview.related.category")}</dt>
                <dd>{t(`goalReview.related.kind.${match.kind}`)}</dd>
                <dt>{t("goalReview.related.recordedStatus")}</dt>
                <dd>{t(`goalReview.related.state.${match.state}`, { defaultValue: statusText(t, match.state) })}</dd>
              </dl>
              <TechnicalDetails>
                <dl className="facts">
                  <dt>{t("goalReview.related.identifier")}</dt>
                  <dd className="mono">{match.exact_key || match.id}</dd>
                  {match.title && !readableText(match.title) && match.title !== (match.exact_key || match.id) && (
                    <>
                      <dt>{t("reviewContent.sourceTitle")}</dt>
                      <dd className="mono">{match.title}</dd>
                    </>
                  )}
                  {match.kind === "basis" && match.exact_key && match.exact_key !== match.id && (
                    <>
                      <dt>{t("reference.basis_version_id")}</dt>
                      <dd className="mono">{match.id}</dd>
                    </>
                  )}
                </dl>
              </TechnicalDetails>
              {match.claim_id && (
                <div>
                  <Button unstyled type="button" className="button" onClick={() => onOpen(match.claim_id!)}>
                    {match.kind === "claim" ? openInDestinationLabel(t, "map") : t("goalReview.related.openClaim")}
                  </Button>
                </div>
              )}
              {match.kind === "basis" && listedBasis.has(match.id) && (
                <div>
                  <a className="button" href={destinationHref("library", "~" + match.id)}>
                    {t("goalReview.related.openLibrary")}
                  </a>
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function GoalReview({
  session,
  goalId,
  onOpen,
}: {
  session: string;
  goalId: string;
  onOpen: (claimId: string) => void;
}) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const queryKey = ["goal-review", session, goalId];
  const [choice, setChoice] = useState<{ id: string; sha256: string } | null>(null);
  const detail = useQuery({
    queryKey,
    refetchInterval: useFallbackInterval(5000),
    queryFn: async ({ signal }) => {
      const goal = await api<Goal>(session, "/api/goal-review?" + new URLSearchParams({ goal: goalId }), { signal });
      if (goal.goal_id.toLowerCase() !== goalId.toLowerCase()) throw new ApiError(409, "goalReview.stale");
      return goal;
    },
  });
  const action = useMutation({
    mutationFn: ({ decision }: { decision: Decision; location: string }) =>
      api<{ claim_id: string }>(session, "/api/goal-review/select", { data: decision }),
    onSuccess: async (result, requested) => {
      await Promise.all(
        [["inbox", session], ["claims"], ["graph", result.claim_id], ["atlas"], queryKey].map((key) =>
          queries.invalidateQueries({ queryKey: key }),
        ),
      );
      if (window.location.hash === requested.location) onOpen(result.claim_id);
    },
    onError: (error) => {
      if (errorKey(error) === "stale") {
        setChoice(null);
        void queries.invalidateQueries({ queryKey });
        void queries.invalidateQueries({ queryKey: ["inbox", session] });
      }
    },
  });

  if (!detail.data) {
    return (
      <>
        <PageHead title={t("review.kinds.choose_conjecture")} />
        <Empty>{t(detail.isError ? `goalReview.errors.${errorKey(detail.error)}` : "common.loading")}</Empty>
      </>
    );
  }
  const goal = detail.data;
  const approved = goal.basis.every((item) => !item.stale);
  const canConfirm = goal.status === "ready" && approved && !detail.isError && goal.candidates.some(hasLean);
  const candidate = goal.candidates.find(
    (item) => item.id === choice?.id && item.sha256 === choice.sha256 && hasLean(item),
  );
  const versions = new Map(goal.basis.map((item) => [item.id, item]));

  return (
    <>
      <PageHead
        title={goal.title}
        note={t(
          goal.status === "ready" && !goal.candidates.length
            ? "goalReview.status.open"
            : `goalReview.status.${goal.status}`,
        )}
        actions={
          goal.status === "selected" && goal.claim_id ? (
            <Button unstyled type="button" className="button" onClick={() => onOpen(goal.claim_id!)}>
              {openInDestinationLabel(t, "map")}
            </Button>
          ) : undefined
        }
      />
      <div className="page-body goal-review">
        <section className="block">
          <h3>{t("goalReview.objective")}</h3>
          <p className="page-note">{goal.objective}</p>
          <p className="inline-note">
            {domainName(t, goal.domain)} · {t(`goalReview.sensitivity.${goal.sensitivity}`)}
          </p>
        </section>
        {goal.status !== "ready" && (
          <p className="inline-note" role="status">
            {t(`goalReview.statusHelp.${goal.status}`)}
          </p>
        )}
        <section className="block">
          <h3>{t("goalReview.basis")}</h3>
          {goal.basis.length ? (
            <ol className="goal-review-list">
              {goal.basis.map((item) => (
                <li className="stack" key={item.id}>
                  <p>
                    <strong>{item.wording}</strong>
                  </p>
                  <p className="field-label">
                    {kindText(t, item.kind)} · {t("goalReview.version", { version: item.version })}
                    {item.stale && <> · {t("goalReview.basisStale")}</>}
                  </p>
                  <Formal value={item.formal} />
                  {item.source != null && (
                    <>
                      <p className="field-label">{t("detail.source")}</p>
                      <Source value={item.source} />
                    </>
                  )}
                  <TechnicalDetails summary={t("goalReview.recordedVersion")}>
                    <dl className="facts">
                      <dt>{t("reference.basis_version_id")}</dt>
                      <dd className="mono">{item.id}</dd>
                      <dt>{t("goalReview.digest")}</dt>
                      <dd className="mono">{item.sha256}</dd>
                    </dl>
                  </TechnicalDetails>
                </li>
              ))}
            </ol>
          ) : (
            <p className="inline-note">{t("goalReview.basisEmpty")}</p>
          )}
        </section>
        <RelatedWork session={session} goalId={goal.goal_id} onOpen={onOpen} />
        {goal.discussion.state !== "none" && (
          <section className="block">
            <h3>{t("goalReview.discussion")}</h3>
            {goal.discussion.state === "unavailable" ? (
              <p className="inline-note">{t("goalReview.discussionUnavailable")}</p>
            ) : (
              <>
                <p className="inline-note">{t("goalReview.discussionHelp")}</p>
                <ol className="goal-review-list">
                  {goal.discussion.alternatives.map((item) => (
                    <li className="stack" key={item.wording}>
                      <p>
                        <strong>{item.wording}</strong>
                      </p>
                      <p>{item.reason}</p>
                      {item.basis_ids.length > 0 && (
                        <>
                          <p className="field-label">{t("goalReview.discussionBasis")}</p>
                          <ul>
                            {item.basis_ids.map((id) => (
                              <li key={id}>
                                {versions.get(id)?.wording || (
                                  <TechnicalDetails summary={t("reviewContent.missingBasis")}>
                                    <span className="mono">{id}</span>
                                  </TechnicalDetails>
                                )}
                              </li>
                            ))}
                          </ul>
                        </>
                      )}
                    </li>
                  ))}
                </ol>
              </>
            )}
          </section>
        )}
        <section className="block">
          <h3>{t("goalReview.candidates")}</h3>
          {goal.candidates.length ? (
            <form
              className="decision"
              aria-busy={action.isPending}
              onSubmit={(event) => {
                event.preventDefault();
                const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
                if (!canConfirm || !candidate || !reason || action.isPending) return;
                action.mutate({
                  decision: {
                    goal_id: goal.goal_id,
                    frame_sha256: goal.frame_sha256,
                    candidate_id: candidate.id,
                    candidate_sha256: candidate.sha256,
                    reason,
                  },
                  location: window.location.hash,
                });
              }}
            >
              {canConfirm && <p className="inline-note">{t("goalReview.confirmHelp")}</p>}
              <ol className="goal-review-list">
                {goal.candidates.map((item) => (
                  <li className="stack" key={item.id}>
                    {canConfirm && hasLean(item) ? (
                      <label className="goal-review-option">
                        <input
                          type="radio"
                          name="conjecture"
                          value={item.id}
                          checked={candidate?.id === item.id}
                          required
                          disabled={action.isPending}
                          onChange={() => setChoice({ id: item.id, sha256: item.sha256 })}
                        />
                        <strong>{item.wording}</strong>
                      </label>
                    ) : (
                      <p>
                        <strong>{item.wording}</strong>
                      </p>
                    )}
                    <p className="field-label">
                      {t(`goalReview.provenance.${item.provenance_kind}`, { defaultValue: item.provenance_kind })}
                      {item.id === goal.selected_candidate_id && <> · {t("goalReview.selectedCandidate")}</>}
                      {!hasLean(item) && <> · {t("goalReview.needsLean")}</>}
                    </p>
                    <Formal value={item.formal} />
                  </li>
                ))}
              </ol>
              {canConfirm && (
                <>
                  <label className="field-label" htmlFor="goal-confirm-reason">
                    {t("review.reason")}
                  </label>
                  <textarea id="goal-confirm-reason" name="reason" rows={2} maxLength={2000} required />
                  <div className="row">
                    <Button unstyled type="submit" className="button primary" disabled={!candidate || action.isPending}>
                      {t(action.isPending ? "goalReview.confirming" : "goalReview.confirm")}
                    </Button>
                  </div>
                </>
              )}
            </form>
          ) : (
            <p className="inline-note">{t("goalReview.candidatesEmpty")}</p>
          )}
        </section>
        {(action.isError || detail.isError) && (
          <p className="status" role="alert" data-error="true">
            {t(`goalReview.errors.${errorKey(action.error ?? detail.error)}`)}
          </p>
        )}
      </div>
    </>
  );
}
