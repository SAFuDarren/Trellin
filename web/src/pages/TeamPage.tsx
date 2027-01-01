import { Button } from "../ui/Button";
import { Badge } from "../ui/Badge";
import { Tabs } from "../ui/Tabs";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { useAgentWork } from "../api/agentWork";
import { ApiError, api } from "../api/client";
import { useTeam, type Doctor, type Team } from "../api/sections";
import { useTeamAgents } from "../api/teamAgents";
import { useTeamRuntimePresence } from "../api/teamSkills";
import { GroupContributionsView } from "../components/GroupContributionsView";
import { ModelConnections } from "../components/ModelConnections";
import { PageHead, SectionLayout } from "../components/SectionLayout";
import { SkillsLibraryView } from "../components/SkillsLibraryView";
import { TeamAgentDetail } from "../components/TeamAgentDetail";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { TeamAgentProfiles } from "../components/TeamAgentProfiles";
import { TeamSquads } from "../components/TeamSquads";
import { destinationHref } from "../shell/spaces";
import { describeJob, formatDurationMs, measurement } from "../shell/workDescriptions";
import { buildWorkspaceActivity } from "../shell/workspaceActivity";
import { StatusMark } from "../ui/StatusMark";
import { errorText } from "../workbench/errorText";
import { activityStateText, harnessName, prettyModel, timeText } from "../workbench/text";
import "../styles/team.css";
import "../styles/team-skills.css";

const PAGES = ["runtimes", "agents", "squads", "skills", "models", "usage", "jobs", "contributions"] as const;
type Page = (typeof PAGES)[number];
type Option = { value: string; label: string };

function recordedSum(values: (string | number | null | undefined)[]): number | null {
  const recorded = values.map(measurement).filter((value) => value !== null);
  return recorded.length ? recorded.reduce((sum, value) => sum + value, 0) : null;
}

function providerName(t: TFunction, provider: string): string {
  return t(`team.providers.${provider}`, { defaultValue: harnessName(provider) });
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
      {/* trellin-native: Compact inline toolbar filter with native keyboard selection and aria-label association. */}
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
  runningJobs,
}: {
  session: string;
  sub: string;
  onOpen: (claimId: string, nodeId?: string) => void;
  runningJobs?: number;
}) {
  const { t } = useTranslation();
  const team = useTeam(session);
  const page: Page = (PAGES as readonly string[]).includes(sub) ? (sub as Page) : "agents";
  const agentId = sub.startsWith("agent/") ? sub.slice("agent/".length) : "";
  const data = team.data;
  const running = runningJobs ?? buildWorkspaceActivity({ jobs: data?.jobs }).countsByKind.proofRuns.running;
  const entry = (key: Page, count?: number) => ({
    key,
    label: t(`team.pages.${key}`),
    href: destinationHref("team", key),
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
          entries: [
            entry("agents"),
            entry("squads"),
            entry("skills"),
            entry("models"),
            entry("jobs", running || undefined),
          ],
        },
        { name: t("team.groups.resources"), entries: [entry("contributions"), entry("runtimes"), entry("usage")] },
      ]}
    >
      {!agentId && <PageHead title={t(`team.pages.${page}`)} note={t(`team.notes.${page}`)} />}
      {page === "contributions" ? (
        <GroupContributionsView />
      ) : page === "models" ? (
        <div className="page-body team-body">
          <ModelConnections session={session} />
        </div>
      ) : agentId ? (
        <TeamAgentDetail key={`${session}/${agentId}`} session={session} id={agentId} onOpenProof={onOpen} />
      ) : page === "squads" ? (
        <TeamSquads key={session} session={session} />
      ) : page === "skills" ? (
        <SkillsLibraryView key={session} session={session} />
      ) : page === "agents" ? (
        <>
          <TeamAgentProfiles key={session} session={session} />
          <section className="page-body" aria-label={t("teamAgents.runHistory")}>
            {team.isError ? (
              <p className="page-empty" role="alert">
                {t("team.unavailable")}
              </p>
            ) : data ? (
              <TechnicalDetails summary={t("teamAgents.runHistory")}>
                <RunHistory data={data} />
              </TechnicalDetails>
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
  const { t, i18n } = useTranslation();
  const checkHeading = useId();
  const presenceHeading = useId();
  const [fresh, setFresh] = useState(0);
  const presence = useTeamRuntimePresence(session);
  const doctor = useQuery({
    queryKey: ["doctor", fresh],
    enabled: fresh > 0,
    queryFn: ({ signal }) => api<Doctor>(session, fresh > 1 ? "/api/doctor?fresh=1" : "/api/doctor", { signal }),
  });
  const failing = doctor.data?.checks.filter((check) => check.status === "fail" || check.status === "warn") ?? [];
  const runtimes = presence.data?.runtimes ?? [];
  return (
    <div className="page-body team-body">
      <div className="team-heading">
        <p className="team-check-summary">{t("team.runtimes.modelsMoved")}</p>
        <a className="button" href={destinationHref("team", "models")}>
          {t("team.runtimes.openModels")}
        </a>
      </div>
      {runtimes.length > 0 && (
        <section className="team-presence-section" aria-labelledby={presenceHeading}>
          <h3 id={presenceHeading}>{t("teamSkills.runtimes.heading")}</h3>
          <div className="table-wrap">
            <table className="table team-table">
              <thead>
                <tr>
                  <th scope="col">{t("teamSkills.runtimes.runtime")}</th>
                  <th scope="col">{t("team.status")}</th>
                  <th scope="col">{t("teamSkills.runtimes.reason")}</th>
                  <th scope="col">{t("teamSkills.runtimes.lastSeen")}</th>
                </tr>
              </thead>
              <tbody>
                {runtimes.map((rt) => (
                  <tr key={rt.id}>
                    <th scope="row">
                      <strong>{rt.name}</strong>
                      <span className="team-secondary">{providerName(t, rt.provider)}</span>
                    </th>
                    <td>
                      <Badge tone={rt.state === "online" ? "ok" : rt.state === "recently_lost" ? "review" : "neutral"}>
                        {t(`teamSkills.runtimes.states.${rt.state}`)}
                      </Badge>
                    </td>
                    <td>{rt.reason}</td>
                    <td>
                      {rt.last_seen_at
                        ? timeText(i18n.language, rt.last_seen_at, true)
                        : t("teamSkills.runtimes.neverSeen")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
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
              <Button
                unstyled
                type="button"
                className="button"
                disabled={doctor.isFetching}
                onClick={() => setFresh((value) => value + 1)}
              >
                {doctor.data ? t("team.check.again") : t("team.check.run")}
              </Button>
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
                    ? errorText(t, doctor.error, "requestErrors.check")
                    : t("team.check.hint")}
            </p>
            {doctor.data && (
              <ul className="checks">
                {doctor.data.checks.map((check) => (
                  <li key={check.id}>
                    <StatusMark kind="check" value={check.status} named />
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

function RunHistory({ data }: { data: Team }) {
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
    <div className="team-body">
      <Filters
        searchLabel={t("team.filters.searchRuns")}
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
                <th scope="col">{t("modelConnections.provider")}</th>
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
                  <td className="num">{formatDurationMs(t, agent.average_ms)}</td>
                  <td className="num">{agent.failures}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="team-empty" role="status">
          {t(entries.length ? "team.noResults" : "team.noRuns")}
        </p>
      )}
    </div>
  );
}

function Usage({ session, data }: { session: string; data: Team }) {
  const { t, i18n } = useTranslation();
  const queries = useQueryClient();
  const profiles = useTeamAgents(session);
  const work = useAgentWork(session);
  const [usageTab, setUsageTab] = useState<"overview" | "errors">("overview");
  const count = new Intl.NumberFormat(i18n.language);
  const usd = new Intl.NumberFormat(i18n.language, { style: "currency", currency: "USD" });
  const tokens = recordedSum(data.agents.flatMap((agent) => [agent.input_tokens, agent.output_tokens]));
  const cost = recordedSum(data.agents.map((agent) => agent.cost_usd));
  const rawLimit = data.budget.policy?.monthly_usd ?? data.budget.policy?.limit_usd;
  const limit = typeof rawLimit === "string" || typeof rawLimit === "number" ? measurement(rawLimit) : null;
  const reserved = measurement(data.budget.month.reserved_usd);
  const unknown = t("team.unknown");

  const savedAgents = profiles.data?.agents ?? [];
  const allTasks = work.data?.tasks ?? [];
  const leaderboard = savedAgents
    .map((agent) => {
      const agentTasks = allTasks.filter((task) => task.agent_id === agent.id);
      const finished = agentTasks.filter((task) =>
        ["delivered", "accepted", "failed", "interrupted", "returned"].includes(task.status),
      );
      const succeeded = finished.filter((task) => task.status === "delivered" || task.status === "accepted");
      const failed = finished.filter((task) => task.status === "failed" || task.status === "interrupted");
      return {
        agent,
        runs: agentTasks.length,
        successRate: finished.length > 0 ? `${Math.round((succeeded.length / finished.length) * 100)}%` : unknown,
        failures: failed.length,
      };
    })
    .sort((a, b) => b.runs - a.runs || a.agent.name.localeCompare(b.agent.name));

  const errorEntries = [
    ...allTasks
      .filter((task) => task.status === "failed" || task.status === "interrupted" || Boolean(task.error))
      .map((task) => ({
        id: `task:${task.id}`,
        actor: task.agent_name || unknown,
        subject: task.title,
        reason: task.error || task.status,
        when: task.updated_at || task.created_at,
      })),
    ...data.jobs
      .filter((job) => job.state === "failed" || job.state === "error" || job.state === "timed_out")
      .map((job) => ({
        id: `job:${job.id}`,
        actor: job.provider ? providerName(t, job.provider) : unknown,
        subject: job.claim_title || job.model || job.id,
        reason: activityStateText(t, job.state),
        when: describeJob(t, job).startedAt || "",
      })),
  ].sort((a, b) => (b.when || "").localeCompare(a.when || ""));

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
      <Tabs
        label={t("teamSkills.usage.tabsLabel")}
        items={[
          { id: "overview", label: t("teamSkills.usage.overviewTab") },
          { id: "errors", label: t("teamSkills.usage.errorsTab", { count: errorEntries.length }) },
        ]}
        value={usageTab}
        onChange={(value) => setUsageTab(value as "overview" | "errors")}
      />
      {usageTab === "errors" ? (
        <section className="team-usage-section" aria-label={t("teamSkills.usage.errorsHeading")}>
          {errorEntries.length > 0 ? (
            <div className="table-wrap">
              <table className="table team-table">
                <thead>
                  <tr>
                    <th scope="col">{t("team.who")}</th>
                    <th scope="col">{t("team.what")}</th>
                    <th scope="col">{t("teamSkills.runtimes.reason")}</th>
                    <th scope="col">{t("team.when")}</th>
                  </tr>
                </thead>
                <tbody>
                  {errorEntries.map((entry) => (
                    <tr key={entry.id}>
                      <th scope="row">{entry.actor}</th>
                      <td>{entry.subject}</td>
                      <td>{entry.reason}</td>
                      <td>{entry.when ? timeText(i18n.language, entry.when, true) : unknown}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="team-empty" role="status">
              {t("teamSkills.usage.noErrors")}
            </p>
          )}
        </section>
      ) : (
        <>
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
              <Button
                unstyled
                type="submit"
                className="button primary"
                disabled={!amount.trim() || updateBudget.isPending}
              >
                {updateBudget.isPending ? t("team.usage.saving") : t("team.usage.save")}
              </Button>
              {limit !== null && (
                <Button
                  unstyled
                  type="button"
                  className="button"
                  disabled={updateBudget.isPending}
                  onClick={() => updateBudget.mutate({ unlimited: true, reason: reason.trim() || undefined })}
                >
                  {t("team.usage.remove")}
                </Button>
              )}
            </div>
            {notice && (
              <p className="team-check-summary" role="status">
                {notice}
              </p>
            )}
            {formError && <p role="alert">{formError}</p>}
          </form>
          {leaderboard.length > 0 && (
            <section className="team-usage-section" aria-label={t("teamSkills.usage.leaderboardHeading")}>
              <h3>{t("teamSkills.usage.leaderboardHeading")}</h3>
              <div className="table-wrap">
                <table className="table team-table">
                  <thead>
                    <tr>
                      <th scope="col">{t("team.pages.agents")}</th>
                      <th scope="col" className="num">
                        {t("team.runs")}
                      </th>
                      <th scope="col" className="num">
                        {t("teamSkills.agentDetail.successRate7d")}
                      </th>
                      <th scope="col" className="num">
                        {t("team.failures")}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {leaderboard.map(({ agent, runs, successRate, failures }) => (
                      <tr key={agent.id}>
                        <th scope="row">
                          <a className="skills-link" href={destinationHref("team", `agent/${agent.id}`)}>
                            {agent.name}
                          </a>
                        </th>
                        <td className="num">{runs}</td>
                        <td className="num">{successRate}</td>
                        <td className="num">{failures}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function Jobs({ data, onOpen }: { data: Team; onOpen: (claimId: string, nodeId?: string) => void }) {
  const { t, i18n } = useTranslation();
  const [query, setQuery] = useState("");
  const [state, setState] = useState("");
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(tick);
  }, []);
  const states = [...new Set([...data.jobs.map((job) => job.state), state])].filter(Boolean);
  const rows = data.jobs.map((job) => ({ job, described: describeJob(t, job, { now }) }));
  const filtered = rows.filter(
    ({ job, described }) =>
      (!state || state === job.state) &&
      includes(query, job.claim_title, job.model, job.provider, described.what, described.actor),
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
        options={states.map((value) => ({ value, label: activityStateText(t, value) }))}
      />
      {filtered.length ? (
        <div className="table-wrap">
          <table className="table team-table">
            <thead>
              <tr>
                <th scope="col">{t("team.status")}</th>
                <th scope="col">{t("team.what")}</th>
                <th scope="col">{t("team.who")}</th>
                <th scope="col">{t("team.claim")}</th>
                <th scope="col">{t("team.when")}</th>
                <th scope="col" className="num">
                  {t("team.took")}
                </th>
              </tr>
            </thead>
            <tbody>
              {filtered.map(({ job, described }) => {
                const claimId = job.claim_id;
                const claim = job.claim_title || (claimId ? t("sidebar.untitled") : t("team.unknown"));
                return (
                  <tr key={job.id}>
                    <td>
                      <span className="team-job-state">
                        <StatusMark kind="job" value={described.state} />
                        {described.stateLabel}
                      </span>
                    </td>
                    <td>{described.what}</td>
                    <td>{described.actorDisplay}</td>
                    <td>
                      {claimId ? (
                        <Button
                          unstyled
                          type="button"
                          className="relation team-relation"
                          onClick={() => onOpen(claimId, job.node_id ?? undefined)}
                        >
                          {claim}
                        </Button>
                      ) : (
                        claim
                      )}
                    </td>
                    <td>{timeText(i18n.language, described.startedAt, true) || t("team.unknown")}</td>
                    <td className="num">{described.durationLabel}</td>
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
