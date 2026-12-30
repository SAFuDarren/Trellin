// SPDX-License-Identifier: Apache-2.0
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  RESEARCH_METHOD_ENGAGEMENTS,
  RESEARCH_METHOD_PERIODS,
  RESEARCH_METHOD_SOURCES,
  RESEARCH_METHOD_TECHNIQUES,
  useResearchMethodActions,
  useResearchMethodsReview,
  type ResearchMethodEngagement,
  type ResearchMethodExample,
  type ResearchMethodPeriod,
  type ResearchMethodSource,
  type ResearchMethodStatus,
  type ResearchMethodTechnique,
} from "../api/researchMethods";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { Field } from "../ui/Field";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { Tabs } from "../ui/Tabs";
import { timeText } from "../workbench/text";
import "../styles/research-methods.css";

type EngagementFilter = "all" | ResearchMethodEngagement;

type EditDraft = {
  exampleId: string;
  revision: number;
  technique: ResearchMethodTechnique;
  engagement: ResearchMethodEngagement;
  summary: string;
  researcherContribution: string;
  aiContribution: string;
  outcome: string;
  outcomeSupported: boolean;
  researcherNote: string;
};

function statusTone(status: ResearchMethodStatus): "ok" | "accent" | "review" | "neutral" {
  if (status === "observed_strength") return "ok";
  if (status === "emerging") return "accent";
  if (status === "suggested_only") return "review";
  return "neutral";
}

function engagementTone(engagement: ResearchMethodEngagement): "ok" | "accent" | "review" | "neutral" {
  if (engagement === "applied") return "ok";
  if (engagement === "evaluated") return "accent";
  if (engagement === "suggested_only") return "review";
  return "neutral";
}

export function ResearchMethodsView({ session, workspace }: { session: string; workspace: string }) {
  const { t, i18n } = useTranslation();
  const [includeRemoved, setIncludeRemoved] = useState(false);
  const [engagementFilter, setEngagementFilter] = useState<EngagementFilter>("all");
  const [techniqueFilter, setTechniqueFilter] = useState<ResearchMethodTechnique | "all">("all");
  const [editing, setEditing] = useState<EditDraft | null>(null);
  const [errorText, setErrorText] = useState<string | null>(null);

  const reviewQuery = useResearchMethodsReview(session, workspace, includeRemoved);
  const { saveScope, saveOverride, setRemoved } = useResearchMethodActions(session, workspace);
  const data = reviewQuery.data;

  const visibleExamples = useMemo(() => {
    const items = data?.examples ?? [];
    return items.filter((item) => {
      if (techniqueFilter !== "all" && item.technique !== techniqueFilter) return false;
      if (engagementFilter !== "all" && item.engagement !== engagementFilter) return false;
      return true;
    });
  }, [data?.examples, engagementFilter, techniqueFilter]);

  const handlePeriodChange = (period: ResearchMethodPeriod) => {
    if (!data || period === data.period) return;
    setErrorText(null);
    saveScope.mutate(
      { period, included_sources: data.included_sources },
      { onError: () => setErrorText(t("researchMethods.errors.scopeFailed")) },
    );
  };

  const handleToggleSource = (source: ResearchMethodSource) => {
    if (!data) return;
    const exists = data.included_sources.includes(source);
    const next = exists ? data.included_sources.filter((item) => item !== source) : [...data.included_sources, source];
    if (!next.length) {
      setErrorText(t("researchMethods.errors.atLeastOneSource"));
      return;
    }
    setErrorText(null);
    saveScope.mutate(
      { period: data.period, included_sources: next },
      { onError: () => setErrorText(t("researchMethods.errors.scopeFailed")) },
    );
  };

  const startEdit = (example: ResearchMethodExample) => {
    setErrorText(null);
    setEditing({
      exampleId: example.id,
      revision: example.revision,
      technique: example.technique,
      engagement: example.engagement,
      summary: example.summary,
      researcherContribution: example.researcher_contribution,
      aiContribution: example.ai_contribution,
      outcome: example.outcome,
      outcomeSupported: example.outcome_supported,
      researcherNote: example.researcher_note,
    });
  };

  const submitEdit = () => {
    if (!editing) return;
    if (!editing.summary.trim()) {
      setErrorText(t("researchMethods.errors.summaryRequired"));
      return;
    }
    setErrorText(null);
    saveOverride.mutate(
      {
        example_id: editing.exampleId,
        revision: editing.revision > 0 ? editing.revision : undefined,
        technique: editing.technique,
        engagement: editing.engagement,
        summary: editing.summary.trim(),
        researcher_contribution: editing.researcherContribution.trim(),
        ai_contribution: editing.aiContribution.trim(),
        outcome: editing.outcome.trim(),
        outcome_supported: editing.outcomeSupported && Boolean(editing.outcome.trim()),
        researcher_note: editing.researcherNote.trim(),
      },
      {
        onSuccess: () => setEditing(null),
        onError: () => setErrorText(t("researchMethods.errors.saveFailed")),
      },
    );
  };

  const handleToggleRemoved = (example: ResearchMethodExample) => {
    setErrorText(null);
    setRemoved.mutate(
      {
        example_id: example.id,
        removed: !example.removed,
        revision: example.revision > 0 ? example.revision : undefined,
      },
      { onError: () => setErrorText(t("researchMethods.errors.saveFailed")) },
    );
  };

  if (reviewQuery.isPending) {
    return (
      <LoadingRegion label={t("researchMethods.loading")}>
        <PlaceholderBar width="60%" />
        <PlaceholderBar width="90%" />
      </LoadingRegion>
    );
  }

  if (reviewQuery.isError || !data) {
    return <LoadError message={t("researchMethods.errors.loadFailed")} onRetry={() => reviewQuery.refetch()} />;
  }

  const engagementTabs: Array<{ id: EngagementFilter; label: string }> = [
    { id: "all", label: t("researchMethods.filters.all") },
    { id: "applied", label: t("researchMethods.engagement.applied") },
    { id: "evaluated", label: t("researchMethods.engagement.evaluated") },
    { id: "suggested_only", label: t("researchMethods.engagement.suggested_only") },
    { id: "ambiguous", label: t("researchMethods.engagement.ambiguous") },
  ];

  return (
    <div className="methods-shell">
      <section className="methods-scope-bar" aria-label={t("researchMethods.scope.heading")}>
        <div className="methods-scope-header">
          <div>
            <h3 className="methods-scope-title">{t("researchMethods.scope.heading")}</h3>
            <p className="methods-hint">{t("researchMethods.subtitle")}</p>
          </div>
          <Badge tone="neutral">{t("researchMethods.privacyBadge")}</Badge>
        </div>

        <div className="methods-scope-controls">
          <div className="methods-choice-group" role="group" aria-label={t("researchMethods.scope.periodLabel")}>
            <span className="methods-choice-label">{t("researchMethods.scope.periodLabel")}</span>
            {RESEARCH_METHOD_PERIODS.map((period) => (
              <Button
                key={period}
                size="compact"
                variant={data.period === period ? "primary" : "ghost"}
                aria-pressed={data.period === period}
                disabled={saveScope.isPending}
                onClick={() => handlePeriodChange(period)}
              >
                {t(`researchMethods.periods.${period}`)}
              </Button>
            ))}
          </div>

          <div className="methods-choice-group" role="group" aria-label={t("researchMethods.scope.sourcesLabel")}>
            <span className="methods-choice-label">{t("researchMethods.scope.sourcesLabel")}</span>
            {RESEARCH_METHOD_SOURCES.map((source) => {
              const active = data.included_sources.includes(source);
              return (
                <Button
                  key={source}
                  size="compact"
                  variant={active ? "primary" : "ghost"}
                  aria-pressed={active}
                  disabled={saveScope.isPending}
                  onClick={() => handleToggleSource(source)}
                >
                  {t(`researchMethods.sources.${source}`)}
                </Button>
              );
            })}
          </div>

          {data.removed_count > 0 || includeRemoved ? (
            <Button
              size="compact"
              variant={includeRemoved ? "primary" : "ghost"}
              aria-pressed={includeRemoved}
              onClick={() => setIncludeRemoved((value) => !value)}
            >
              {includeRemoved
                ? t("researchMethods.scope.hideRemoved")
                : t("researchMethods.scope.showRemoved", { count: data.removed_count })}
            </Button>
          ) : null}
        </div>
      </section>

      {errorText ? (
        <p className="methods-hint" role="alert">
          {errorText}
        </p>
      ) : null}

      <div className="methods-grid">
        <section className="methods-panel" aria-labelledby="methods-strengths-heading">
          <h3 id="methods-strengths-heading" className="methods-panel-title">
            {t("researchMethods.strengths.heading")}
          </h3>
          {data.strengths.length > 0 ? (
            <ul className="methods-list">
              {data.strengths.map((strength) => (
                <li key={strength.technique} className="methods-practice-card">
                  <div className="methods-card-top">
                    <strong>{t(`researchMethods.techniques.${strength.technique}`)}</strong>
                    <Badge tone="ok">{t("researchMethods.status.observed_strength")}</Badge>
                  </div>
                  <p className="methods-hint">
                    {t("researchMethods.strengths.detail", {
                      uses: strength.applied_or_evaluated_count,
                      contexts: strength.distinct_contexts,
                      recent: strength.recent_uses,
                    })}
                  </p>
                  <div className="methods-actions">
                    <Button
                      size="compact"
                      variant="ghost"
                      onClick={() => {
                        setTechniqueFilter(strength.technique);
                        setEngagementFilter("all");
                      }}
                    >
                      {t("researchMethods.strengths.viewExamples", { count: strength.example_ids.length })}
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="methods-hint">{t("researchMethods.strengths.none")}</p>
          )}
        </section>

        <section className="methods-panel" aria-labelledby="methods-practice-heading">
          <h3 id="methods-practice-heading" className="methods-panel-title">
            {t("researchMethods.practice.heading")}
          </h3>
          {data.practice_opportunities.length > 0 ? (
            <ul className="methods-list">
              {data.practice_opportunities.map((opp) => (
                <li key={`${opp.technique}-${opp.basis}`} className="methods-practice-card">
                  <div className="methods-card-top">
                    <strong>{t(`researchMethods.techniques.${opp.technique}`)}</strong>
                    <Badge tone="review">{t(`researchMethods.practice.basis.${opp.basis}`)}</Badge>
                  </div>
                  <p className="methods-hint">
                    {t(`researchMethods.practice.prompt.${opp.technique}`, {
                      target: opp.target_label || t("researchMethods.practice.currentProject"),
                    })}
                  </p>
                  <a className="methods-link" href={opp.target_href}>
                    {t("researchMethods.practice.openTarget", {
                      target: opp.target_label || t("researchMethods.practice.currentProject"),
                    })}
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <p className="methods-hint">{t("researchMethods.practice.none")}</p>
          )}
        </section>

        <section className="methods-panel" aria-labelledby="methods-limits-heading">
          <h3 id="methods-limits-heading" className="methods-panel-title">
            {t("researchMethods.limits.heading")}
          </h3>
          <ul className="methods-limits-list">
            {data.evidence_limits.map((limit) => (
              <li key={limit.code}>
                {limit.code === "narrow_sources"
                  ? t("researchMethods.limits.narrow_sources", {
                      sources: limit.excluded_sources.map((src) => t(`researchMethods.sources.${src}`)).join(", "),
                    })
                  : t(`researchMethods.limits.${limit.code}`, { count: limit.count })}
              </li>
            ))}
          </ul>
        </section>
      </div>

      {data.summaries.length > 0 ? (
        <section className="methods-panel" aria-labelledby="methods-breakdown-heading">
          <div className="methods-scope-header">
            <h3 id="methods-breakdown-heading" className="methods-panel-title">
              {t("researchMethods.breakdown.heading")}
            </h3>
            {techniqueFilter !== "all" ? (
              <Button size="compact" variant="ghost" onClick={() => setTechniqueFilter("all")}>
                {t("researchMethods.filters.clearTechnique")}
              </Button>
            ) : null}
          </div>
          <ul className="methods-list">
            {data.summaries.map((summary) => (
              <li key={summary.technique} className="methods-summary-card">
                <div className="methods-card-top">
                  <div className="methods-badges">
                    <strong>{t(`researchMethods.techniques.${summary.technique}`)}</strong>
                    <Badge tone={statusTone(summary.status)}>{t(`researchMethods.status.${summary.status}`)}</Badge>
                  </div>
                  <Button
                    size="compact"
                    variant={techniqueFilter === summary.technique ? "primary" : "ghost"}
                    onClick={() => setTechniqueFilter((cur) => (cur === summary.technique ? "all" : summary.technique))}
                  >
                    {t("researchMethods.breakdown.filterCount", { count: summary.total_examples })}
                  </Button>
                </div>
                <div className="methods-meta">
                  <span>
                    {t("researchMethods.breakdown.appliedEvaluated", {
                      count: summary.applied_count + summary.evaluated_count,
                    })}
                  </span>
                  <span>{t("researchMethods.breakdown.aiSuggested", { count: summary.suggested_only_count })}</span>
                  <span>{t("researchMethods.breakdown.ambiguous", { count: summary.ambiguous_count })}</span>
                  <span>{t("researchMethods.breakdown.contexts", { count: summary.distinct_contexts })}</span>
                  <span>{t("researchMethods.breakdown.recent", { count: summary.recent_uses })}</span>
                  <span>
                    {t("researchMethods.breakdown.lastUsed", {
                      time: timeText(i18n.language, summary.last_used_at, true),
                    })}
                  </span>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="methods-panel" aria-labelledby="methods-examples-heading">
        <div className="methods-scope-header">
          <h3 id="methods-examples-heading" className="methods-panel-title">
            {t("researchMethods.examples.heading")}
          </h3>
          <Tabs
            label={t("researchMethods.filters.engagementLabel")}
            items={engagementTabs}
            value={engagementFilter}
            onChange={(value) => setEngagementFilter(value as EngagementFilter)}
          />
        </div>

        {visibleExamples.length === 0 ? (
          <EmptyState
            title={t("researchMethods.empty.title")}
            reason={
              data.examples.length === 0
                ? t("researchMethods.empty.noRecordsReason")
                : t("researchMethods.empty.filteredReason")
            }
          />
        ) : (
          <ul className="methods-list">
            {visibleExamples.map((example) => {
              const isEditing = editing?.exampleId === example.id;
              return (
                <li key={example.id} className="methods-example-card" data-removed={example.removed ? "true" : "false"}>
                  <div className="methods-card-top">
                    <div className="methods-badges">
                      <Badge tone="neutral">{t(`researchMethods.techniques.${example.technique}`)}</Badge>
                      <Badge tone={engagementTone(example.engagement)}>
                        {t(`researchMethods.engagement.${example.engagement}`)}
                      </Badge>
                      <Badge tone="neutral">{t(`researchMethods.sources.${example.source_kind}`)}</Badge>
                      {example.corrected ? <Badge tone="accent">{t("researchMethods.badges.corrected")}</Badge> : null}
                      {example.removed ? <Badge tone="review">{t("researchMethods.badges.removed")}</Badge> : null}
                    </div>
                    <div className="methods-actions">
                      <Button size="compact" variant="ghost" onClick={() => startEdit(example)}>
                        {t("researchMethods.actions.correct")}
                      </Button>
                      <Button
                        size="compact"
                        variant="ghost"
                        disabled={setRemoved.isPending}
                        onClick={() => handleToggleRemoved(example)}
                      >
                        {example.removed ? t("researchMethods.actions.restore") : t("researchMethods.actions.remove")}
                      </Button>
                    </div>
                  </div>

                  <div className="methods-meta">
                    <span>{example.context_label}</span>
                    <span>{timeText(i18n.language, example.occurred_at, true)}</span>
                    <a className="methods-link" href={example.source_href}>
                      {t("researchMethods.examples.openSource")}
                    </a>
                  </div>

                  <p className="methods-summary-text">{example.summary}</p>
                  <blockquote className="methods-excerpt">{example.source_excerpt}</blockquote>

                  <div className="methods-contrib-grid">
                    <div className="methods-contrib-box">
                      <span className="methods-contrib-label">{t("researchMethods.examples.researcherLabel")}</span>
                      <p className="methods-contrib-text">
                        {example.researcher_contribution || t("researchMethods.examples.noResearcherContribution")}
                      </p>
                    </div>
                    <div className="methods-contrib-box">
                      <span className="methods-contrib-label">{t("researchMethods.examples.aiLabel")}</span>
                      <p className="methods-contrib-text">
                        {example.ai_contribution || t("researchMethods.examples.noAiContribution")}
                      </p>
                    </div>
                  </div>

                  <div className="methods-outcome-row">
                    <strong>{t("researchMethods.examples.outcomeLabel")}</strong>
                    <span>
                      {example.outcome_supported && example.outcome
                        ? example.outcome
                        : t("researchMethods.examples.noSupportedOutcome")}
                    </span>
                  </div>

                  {example.researcher_note ? (
                    <p className="methods-hint">
                      <strong>{t("researchMethods.examples.noteLabel")}</strong> {example.researcher_note}
                    </p>
                  ) : null}

                  {isEditing && editing ? (
                    <div className="methods-editor" role="form" aria-label={t("researchMethods.editor.heading")}>
                      <div className="methods-choice-group">
                        <span className="methods-choice-label">{t("researchMethods.editor.technique")}</span>
                        {RESEARCH_METHOD_TECHNIQUES.map((tech) => (
                          <Button
                            key={tech}
                            size="compact"
                            variant={editing.technique === tech ? "primary" : "ghost"}
                            aria-pressed={editing.technique === tech}
                            onClick={() => setEditing({ ...editing, technique: tech })}
                          >
                            {t(`researchMethods.techniques.${tech}`)}
                          </Button>
                        ))}
                      </div>

                      <div className="methods-choice-group">
                        <span className="methods-choice-label">{t("researchMethods.editor.engagement")}</span>
                        {RESEARCH_METHOD_ENGAGEMENTS.map((eng) => (
                          <Button
                            key={eng}
                            size="compact"
                            variant={editing.engagement === eng ? "primary" : "ghost"}
                            aria-pressed={editing.engagement === eng}
                            onClick={() => setEditing({ ...editing, engagement: eng })}
                          >
                            {t(`researchMethods.engagement.${eng}`)}
                          </Button>
                        ))}
                      </div>

                      <Field label={t("researchMethods.editor.summary")}>
                        {(props) => (
                          <textarea
                            {...props}
                            rows={2}
                            maxLength={400}
                            value={editing.summary}
                            onChange={(event) => setEditing({ ...editing, summary: event.target.value })}
                          />
                        )}
                      </Field>
                      <Field label={t("researchMethods.editor.researcherContribution")}>
                        {(props) => (
                          <textarea
                            {...props}
                            rows={2}
                            maxLength={400}
                            value={editing.researcherContribution}
                            onChange={(event) => setEditing({ ...editing, researcherContribution: event.target.value })}
                          />
                        )}
                      </Field>
                      <Field label={t("researchMethods.editor.aiContribution")}>
                        {(props) => (
                          <textarea
                            {...props}
                            rows={2}
                            maxLength={400}
                            value={editing.aiContribution}
                            onChange={(event) => setEditing({ ...editing, aiContribution: event.target.value })}
                          />
                        )}
                      </Field>
                      <Field label={t("researchMethods.editor.outcome")}>
                        {(props) => (
                          <input
                            {...props}
                            type="text"
                            maxLength={300}
                            value={editing.outcome}
                            onChange={(event) =>
                              setEditing({
                                ...editing,
                                outcome: event.target.value,
                                outcomeSupported: Boolean(event.target.value.trim()),
                              })
                            }
                          />
                        )}
                      </Field>
                      <Field label={t("researchMethods.editor.note")}>
                        {(props) => (
                          <input
                            {...props}
                            type="text"
                            maxLength={500}
                            value={editing.researcherNote}
                            onChange={(event) => setEditing({ ...editing, researcherNote: event.target.value })}
                          />
                        )}
                      </Field>

                      <div className="methods-actions">
                        <Button variant="primary" size="compact" disabled={saveOverride.isPending} onClick={submitEdit}>
                          {t("researchMethods.actions.saveCorrection")}
                        </Button>
                        <Button variant="ghost" size="compact" onClick={() => setEditing(null)}>
                          {t("common.cancel")}
                        </Button>
                      </div>
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
