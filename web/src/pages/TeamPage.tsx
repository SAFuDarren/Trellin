import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { ApiError, api } from "../api/client";
import { useTeam, type Doctor, type Job, type Team } from "../api/sections";
import { Clock, Mark, Spin } from "../components/Icons";
import { ModelConnections } from "../components/ModelConnections";
import { PageHead, SectionLayout } from "../components/SectionLayout";
import { TeamAgentDetail } from "../components/TeamAgentDetail";
import { TeamAgentProfiles } from "../components/TeamAgentProfiles";
import { TeamSquads } from "../components/TeamSquads";
import { href } from "../shell/route";
import { harnessName, modelName, prettyModel, timeText } from "../workbench/text";
import "../styles/team.css";

const PAGES = ["runtimes", "agents", "squads", "models", "usage", "jobs"] as const;
type Page = (typeof PAGES)[number];
type Option = { value: string; label: string };
const WAITING = new Set(["queued", "waiting_retry"]);

function measurement(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function recordedSum(values: (string | number | null | undefined)[]): number | null {
  const recorded = values.map(measurement).filter((value) => value !== null);
  return recorded.length ? recorded.reduce((sum, value) => sum + value, 0) : null;
}

function duration(t: TFunction, ms: string | number | null | undefined): string {
  const value = measurement(ms);
  if (value === null) return t("team.unknown");
  const seconds = Math.round(value / 1000);
  return seconds < 60
    ? t("team.seconds", { count: seconds })
    : t("team.minutes", { minutes: Math.floor(seconds / 60), seconds: seconds % 60 });
}

function providerName(t: TFunction, provider: string): string {
  return t(`team.providers.${provider}`, { defaultValue: harnessName(provider) });
}

function jobLabel(t: TFunction, job: Job): string {
  if (job.model_job || job.model) return modelName(t, job);
  if (job.kind === "verify")
    return (
      t("activityKind.lean") + (job.target ? " · " + t(`team.targets.${job.target}`, { defaultValue: job.target }) : "")
    );
  return t("activityKind.task") + " · " + job.kind;
}

function includes(query: string, ...values: (string | null | undefined)[]) {
  const needle = query.trim().toLowerCase();
  return !needle || values.some((value) => value?.toLowerCase().includes(needle));
}

function Filters({
  searchLabel,
  filterLabel,
  all,
  query,
  onSearch,
  filter,
  onFilter,
  options,
}: {
  searchLabel: string;
  filterLabel: string;
  all: string;
  query: string;
  onSearch: (query: string) => void;
  filter: string;
  onFilter: (filter: string) => void;
  options: Option[];
}) {
  return (
    <div className="team-tools">
      <label className="search-field">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="11" cy="11" r="6.5" />
          <path d="m20 20-4.2-4.2" />
        </svg>
        <input
          type="search"
          aria-label={searchLabel}
          placeholder={searchLabel}
          value={query}
          onChange={(event) => onSearch(event.target.value)}
        />
      </label>
      <select aria-label={filterLabel} value={filter} onChange={(event) => onFilter(event.target.value)}>
        <option value="">{all}</option>
        {options.map(({ value, label }) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
    </div>
  );
}

export function TeamPage({
  session,
  sub,
  onOpen,
}: {
  session: string;
  sub: string;
  onOpen: (claimId: string, nodeId?: string) => void;
}) {
  const { t } = useTranslation();
  const team = useTeam(session);
  const page: Page = (PAGES as readonly string[]).includes(sub) ? (sub as Page) : "agents";
  const agentId = sub.startsWith("agent/") ? sub.slice("agent/".length) : "";
  const data = team.data;
  const running = data?.jobs.filter((job) => job.state === "running").length ?? 0;
  const entry = (key: Page, count?: number) => ({
    key,
    label: t(`team.pages.${key}`),
    href: href("team", key),
    current: page === key,
    count,
    countTone: key === "jobs" && running > 0 ? ("live" as const) : undefined,
  });
  return (
    <SectionLayout
      title={t("rail.team")}
      groups={[
        {
          name: t("team.groups.agents"),
          entries: [entry("agents"), entry("squads"), entry("models"), entry("jobs", running || undefined)],
        },
        { name: t("team.groups.resources"), entries: [entry("runtimes"), entry("usage")] },
      ]}
    >
      {!agentId && <PageHead title={t(`team.pages.${page}`)} note={t(`team.notes.${page}`)} />}
      {page === "models" ? (
        <div className="page-body team-body">
          <ModelConnections session={session} />
        </div>
      ) : agentId ? (
        <TeamAgentDetail key={`${session}/${agentId}`} session={session} id={agentId} onOpenProof={onOpen} />
      ) : page === "squads" ? (
        <TeamSquads key={session} session={session} />
      ) : page === "agents" ? (
        <>
          <TeamAgentProfiles key={session} session={session} />
          <section aria-label={t("teamAgents.runHistory")}>
            <header className="page-body team-agent-history-heading">
              <h3>{t("teamAgents.runHistory")}</h3>
            </header>
            {team.isError ? (
              <p className="page-empty" role="alert">
                {t("team.unavailable")}
              </p>
            ) : data ? (
              <Agents data={data} />
            ) : (
              <p className="page-empty" role="status">
                {t("common.loading")}
              </p>
            )}
          </section>
        </>
      ) : team.isError ? (
        <p className="page-empty" role="alert">
          {t("team.unavailable")}
        </p>
      ) : !data ? (
        <p className="page-empty" role="status">
          {t("common.loading")}
        </p>
      ) : page === "runtimes" ? (
        <Runtimes session={session} data={data} />
      ) : page === "usage" ? (
        <Usage session={session} data={data} />
      ) : (
        <Jobs data={data} onOpen={onOpen} />
      )}
    </SectionLayout>
  );
}

function Runtimes({ session, data }: { session: string; data: Team }) {
  const { t } = useTranslation();
  const checkHeading = useId();
  const [fresh, setFresh] = useState(0);
  const doctor = useQuery({
    queryKey: ["doctor", fresh],
    enabled: fresh > 0,
    queryFn: ({ signal }) => api<Doctor>(session, fresh > 1 ? "/api/doctor?fresh=1" : "/api/doctor", { signal }),
  });
  const failing = doctor.data?.checks.filter((check) => check.status === "fail" || check.status === "warn") ?? [];
  return (
    <div className="page-body team-body">
      <ModelConnections session={session} />
      <details className="team-diagnostics">
        <summary>{t("team.diagnostics.title")}</summary>
        <div className="team-diagnostics-body">
          <div className="table-wrap">
            <table className="table team-table">
              <thead>
                <tr>
                  <th scope="col">{t("team.computer")}</th>
                  <th scope="col">{t("team.system")}</th>
                  <th scope="col">{t("team.architecture")}</th>
                  <th scope="col">{t("team.python")}</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <th scope="row">
                    <strong>{data.machine.name || t("team.unnamedMachine")}</strong>
                    <span className="team-secondary">{t("team.thisMachine")}</span>
                  </th>
                  <td>{data.machine.system || t("team.unknown")}</td>
                  <td>{data.machine.arch || t("team.unknown")}</td>
                  <td>{data.machine.python || t("team.unknown")}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <section className="team-environment" aria-labelledby={checkHeading}>
            <header className="team-heading">
              <h3 id={checkHeading}>{t("team.check.title")}</h3>
              <button
                type="button"
                className="button"
                disabled={doctor.isFetching}
                onClick={() => setFresh((value) => value + 1)}
              >
                {doctor.data ? t("team.check.again") : t("team.check.run")}
              </button>
            </header>
            <p className="team-check-summary" role="status">
              {doctor.isFetching
                ? t("team.check.running")
                : doctor.data
                  ? failing.length
                    ? t("team.check.problems", { count: failing.length })
                    : t("team.check.allGood", {
                        count: doctor.data.checks.filter((check) => check.status === "ok").length,
                      })
                  : doctor.isError
                    ? doctor.error.message
                    : t("team.check.hint")}
            </p>
            {doctor.data && (
              <ul className="checks">
                {doctor.data.checks.map((check) => (
                  <li key={check.id}>
                    <span
                      className="status-dot"
                      data-tone={
                        check.status === "ok"
                          ? "ok"
                          : check.status === "fail"
                            ? "bad"
                            : check.status === "warn"
                              ? "warn"
                              : "none"
                      }
                    />
                    <span>{check.title}</span>
                    <span className="detail">
                      {check.status === "ok" || !check.fix ? check.detail : `${check.detail} — ${check.fix}`}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </details>
    </div>
  );
}

function Agents({ data }: { data: Team }) {
  const { t, i18n } = useTranslation();
  const [query, setQuery] = useState("");
  const [provider, setProvider] = useState("");
  const agents = data.agents.map((agent) => ({
    ...agent,
    name: providerName(t, agent.provider),
    key: agent.provider + "/" + (agent.model ?? ""),
  }));
  const verifier = {
    ...data.verifier,
    name: t("team.verifier"),
    provider: "lean",
    model: null,
    key: "verifier",
  };
  const entries = data.verifier.runs > 0 ? [...agents, verifier] : agents;
  const providers = new Map(entries.map(({ provider: value, name }) => [value, name]));
  if (provider && !providers.has(provider)) providers.set(provider, providerName(t, provider));
  const filtered = entries.filter(
    (agent) =>
      (!provider || provider === agent.provider) &&
      includes(query, agent.name, agent.provider, agent.model, agent.model && prettyModel(agent.model)),
  );
  return (
    <div className="page-body team-body">
      <Filters
        searchLabel={t("team.filters.searchAgents")}
        filterLabel={t("team.filters.provider")}
        all={t("team.filters.allProviders")}
        query={query}
        onSearch={setQuery}
        filter={provider}
        onFilter={setProvider}
        options={[...providers].map(([value, label]) => ({ value, label }))}
      />
      {filtered.length ? (
        <div className="table-wrap">
          <table className="table team-table">
            <thead>
              <tr>
                <th scope="col">{t("team.agent")}</th>
                <th scope="col">{t("team.recordedModel")}</th>
                <th scope="col">{t("team.lastRun")}</th>
                <th scope="col" className="num">
                  {t("team.runs")}
                </th>
                <th scope="col" className="num">
                  {t("team.average")}
                </th>
                <th scope="col" className="num">
                  {t("team.failures")}
                </th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((agent) => (
                <tr key={agent.key}>
                  <th scope="row">{agent.name}</th>
                  <td>{agent.model ? prettyModel(agent.model) : t("team.unknown")}</td>
                  <td>{timeText(i18n.language, agent.last_at, true) || t("team.unknown")}</td>
                  <td className="num">{agent.runs}</td>
                  <td className="num">{duration(t, agent.average_ms)}</td>
                  <td className="num">{agent.failures}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="team-empty" role="status">
          {t(entries.length ? "team.noResults" : "team.noAgents")}
        </p>
      )}
    </div>
  );
}

function Usage({ session, data }: { session: string; data: Team }) {
  const { t, i18n } = useTranslation();
  const queries = useQueryClient();
  const count = new Intl.NumberFormat(i18n.language);
  const usd = new Intl.NumberFormat(i18n.language, { style: "currency", currency: "USD" });
  const tokens = recordedSum(data.agents.flatMap((agent) => [agent.input_tokens, agent.output_tokens]));
  const cost = recordedSum(data.agents.map((agent) => agent.cost_usd));
  const rawLimit = data.budget.policy?.monthly_usd ?? data.budget.policy?.limit_usd;
  const limit = typeof rawLimit === "string" || typeof rawLimit === "number" ? measurement(rawLimit) : null;
  const reserved = measurement(data.budget.month.reserved_usd);
  const unknown = t("team.unknown");

  const [amount, setAmount] = useState(() => (limit === null ? "" : String(limit)));
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    setAmount(limit === null ? "" : String(limit));
  }, [limit]);

  const updateBudget = useMutation({
    mutationFn: (payload: { limit_usd?: string; unlimited?: boolean; reason?: string }) =>
      api<Team["budget"]>(session, "/api/model-budget", { data: payload }),
    onSuccess: (_updated, variables) => {
      setFormError(null);
      setReason("");
      setNotice(variables.unlimited ? t("team.usage.removed") : t("team.usage.saved"));
      void queries.invalidateQueries({ queryKey: ["team"] });
    },
    onError: (err) => {
      setNotice(null);
      const key = err instanceof ApiError ? err.message : "team.usage.unavailable";
      setFormError(t(key, { defaultValue: t("team.usage.unavailable") }));
    },
  });

  return (
    <div className="page-body team-body">
      <dl className="team-usage">
        <div>
          <dt>{t("team.usage.month")}</dt>
          <dd>
            {reserved === null ? unknown : usd.format(reserved)}
            <span className="team-secondary">
              {limit === null ? t("team.usage.noLimit") : t("team.usage.limit", { limit: usd.format(limit) })}
            </span>
          </dd>
        </div>
        <div>
          <dt>{t("team.usage.tokens")}</dt>
          <dd>
            {tokens === null ? unknown : count.format(tokens)}
            <span className="team-secondary">{t("team.usage.allTime")}</span>
          </dd>
        </div>
        <div>
          <dt>{t("team.usage.cost")}</dt>
          <dd>
            {cost === null ? unknown : usd.format(cost)}
            <span className="team-secondary">{t("team.usage.recorded")}</span>
          </dd>
        </div>
      </dl>
      <form
        className="team-budget-form"
        aria-label={t("team.usage.allowanceTitle")}
        onSubmit={(event) => {
          event.preventDefault();
          if (updateBudget.isPending) return;
          const trimmed = amount.trim();
          const parsed = Number(trimmed);
          if (!trimmed || !Number.isFinite(parsed) || parsed < 0) {
            setNotice(null);
            setFormError(t("team.usage.invalidAmount"));
            return;
          }
          setFormError(null);
          updateBudget.mutate({ limit_usd: trimmed, reason: reason.trim() || undefined });
        }}
      >
        <h3>{t("team.usage.allowanceTitle")}</h3>
        <div className="team-budget-fields">
          <label>
            <span>{t("team.usage.amountLabel")}</span>
            <input
              type="text"
              inputMode="decimal"
              placeholder="20"
              value={amount}
              disabled={updateBudget.isPending}
              onChange={(event) => {
                setAmount(event.target.value);
                setFormError(null);
                setNotice(null);
              }}
            />
          </label>
          <label>
            <span>{t("team.usage.reasonLabel")}</span>
            <input
              type="text"
              placeholder={t("team.usage.reasonPlaceholder")}
              maxLength={500}
              value={reason}
              disabled={updateBudget.isPending}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
        </div>
        <div className="team-budget-actions">
          <button type="submit" className="button primary" disabled={!amount.trim() || updateBudget.isPending}>
            {updateBudget.isPending ? t("team.usage.saving") : t("team.usage.save")}
          </button>
          {limit !== null && (
            <button
              type="button"
              className="button"
              disabled={updateBudget.isPending}
              onClick={() => updateBudget.mutate({ unlimited: true, reason: reason.trim() || undefined })}
            >
              {t("team.usage.remove")}
            </button>
          )}
        </div>
        {notice && (
          <p className="team-check-summary" role="status">
            {notice}
          </p>
        )}
        {formError && <p role="alert">{formError}</p>}
      </form>
    </div>
  );
}

function Jobs({ data, onOpen }: { data: Team; onOpen: (claimId: string, nodeId?: string) => void }) {
  const { t, i18n } = useTranslation();
  const [query, setQuery] = useState("");
  const [state, setState] = useState("");
  const stateLabel = (value: string) => t(`activityState.${value}`, { defaultValue: value });
  const states = [...new Set([...data.jobs.map((job) => job.state), state])].filter(Boolean);
  const filtered = data.jobs.filter(
    (job) =>
      (!state || state === job.state) && includes(query, job.claim_title, job.model, job.provider, jobLabel(t, job)),
  );
  return (
    <div className="page-body team-body">
      <Filters
        searchLabel={t("team.filters.searchJobs")}
        filterLabel={t("team.filters.state")}
        all={t("team.filters.allStates")}
        query={query}
        onSearch={setQuery}
        filter={state}
        onFilter={setState}
        options={states.map((value) => ({ value, label: stateLabel(value) }))}
      />
      {filtered.length ? (
        <div className="table-wrap">
          <table className="table team-table">
            <thead>
              <tr>
                <th scope="col">{t("team.status")}</th>
                <th scope="col">{t("team.what")}</th>
                <th scope="col">{t("team.claim")}</th>
                <th scope="col">{t("team.when")}</th>
                <th scope="col" className="num">
                  {t("team.took")}
                </th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((job) => {
                const claimId = job.claim_id;
                const claim = job.claim_title || (claimId ? t("sidebar.untitled") : t("team.unknown"));
                return (
                  <tr key={job.id}>
                    <td>
                      <span className="team-job-state">
                        {job.state === "running" ? (
                          <Spin />
                        ) : WAITING.has(job.state) ? (
                          <Clock />
                        ) : (
                          <Mark
                            tone={
                              job.state === "failed" || job.failure_code ? "bad" : job.state === "succeeded" ? "ok" : ""
                            }
                          />
                        )}
                        {stateLabel(job.state)}
                      </span>
                    </td>
                    <td>{jobLabel(t, job)}</td>
                    <td>
                      {claimId ? (
                        <button
                          type="button"
                          className="relation team-relation"
                          onClick={() => onOpen(claimId, job.node_id ?? undefined)}
                        >
                          {claim}
                        </button>
                      ) : (
                        claim
                      )}
                    </td>
                    <td>
                      {timeText(i18n.language, job.running_since || job.submitted_at || job.enqueued_at, true) ||
                        t("team.unknown")}
                    </td>
                    <td className="num">{duration(t, job.execution_ms)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="team-empty" role="status">
          {t(data.jobs.length ? "team.noResults" : "team.noJobs")}
        </p>
      )}
    </div>
  );
}
