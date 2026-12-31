import { useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import {
  useAddReadingRemark,
  useIngestReadingPaper,
  usePaperReading,
  usePromoteReadingIdea,
  useSaveReadingSource,
  useTriageReadingPaper,
  type ReadingPaper,
  type ReadingTriageFilter,
} from "../api/reading";
import { destinationHref } from "../shell/spaces";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { LoadError, LoadingRegion } from "../ui/LoadingState";
import { Empty } from "./SectionLayout";
import "../styles/paper-reading.css";

const FILTERS: readonly ReadingTriageFilter[] = ["unread", "deep_read", "finished", "skipped", "all"];

export function PaperReadingView({
  session,
  initialPaperId = "",
  onOpenClaim,
}: {
  session: string;
  initialPaperId?: string;
  onOpenClaim?: (claimId: string) => void;
}) {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<ReadingTriageFilter>("all");
  const [query, setQuery] = useState("");
  const [activePaperId, setActivePaperId] = useState(initialPaperId);
  const [showIngest, setShowIngest] = useState(false);
  const [showSources, setShowSources] = useState(false);
  const [promotingId, setPromotingId] = useState<string | null>(null);
  const [notice, setNotice] = useState("");

  // Ingest form state
  const [title, setTitle] = useState("");
  const [authors, setAuthors] = useState("");
  const [source, setSource] = useState("arXiv");
  const [sourceId, setSourceId] = useState("");
  const [version, setVersion] = useState("v1");
  const [coreClaim, setCoreClaim] = useState("");
  const [methodSummary, setMethodSummary] = useState("");
  const [resultSummary, setResultSummary] = useState("");

  // Source digest form state
  const [srcName, setSrcName] = useState("");
  const [srcType, setSrcType] = useState<"arxiv" | "crossref" | "local" | "manual">("arxiv");
  const [srcTopics, setSrcTopics] = useState("");

  // Deep-read & remark form state
  const [progressDraft, setProgressDraft] = useState(0);
  const [positionDraft, setPositionDraft] = useState("");
  const [remarkKind, setRemarkKind] = useState<"remark" | "highlight" | "discussion">("remark");
  const [remarkAnchor, setRemarkAnchor] = useState("");
  const [remarkText, setRemarkText] = useState("");

  // Promote-to-idea form state
  const [ideaTitle, setIdeaTitle] = useState("");
  const [ideaNote, setIdeaNote] = useState("");
  const [ideaRelation, setIdeaRelation] = useState<"extension" | "corollary" | "related" | "note">("related");

  const reading = usePaperReading(session, filter, query);
  const ingest = useIngestReadingPaper(session);
  const saveSource = useSaveReadingSource(session);
  const triage = useTriageReadingPaper(session);
  const addRemark = useAddReadingRemark(session);
  const promote = usePromoteReadingIdea(session);

  const papers = reading.data?.papers ?? [];
  const sources = reading.data?.sources ?? [];
  const suggestions = reading.data?.suggestions ?? [];
  const counts = reading.data?.counts ?? { unread: 0, deep_read: 0, skipped: 0, finished: 0 };
  const activePaper: ReadingPaper | undefined = papers.find((item) => item.id === activePaperId);

  useEffect(() => {
    if (activePaper) {
      setProgressDraft(activePaper.progress_percent);
      setPositionDraft(activePaper.last_position);
    }
  }, [activePaper]);

  async function handleIngest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!title.trim() || !coreClaim.trim()) return;
    setNotice("");
    const result = await ingest.mutateAsync({
      title: title.trim(),
      authors: authors.trim(),
      source: source.trim() || "arXiv",
      source_id: sourceId.trim(),
      version: version.trim(),
      core_claim: coreClaim.trim(),
      method_summary: methodSummary.trim(),
      result_summary: resultSummary.trim(),
    });
    setTitle("");
    setAuthors("");
    setSourceId("");
    setCoreClaim("");
    setMethodSummary("");
    setResultSummary("");
    setShowIngest(false);
    setNotice(result.deduplicated ? t("reading.deduplicatedNotice") : t("reading.ingestedNotice"));
  }

  async function handleSaveSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!srcName.trim()) return;
    const topics = srcTopics
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
    await saveSource.mutateAsync({ name: srcName.trim(), source_type: srcType, topics, digest_enabled: true });
    setSrcName("");
    setSrcTopics("");
    setNotice(t("reading.sourceSaved"));
  }

  async function handleSaveProgress(paper: ReadingPaper, markFinished = false) {
    setNotice("");
    await triage.mutateAsync({
      paper_id: paper.id,
      triage_state: markFinished ? "finished" : paper.triage_state === "unread" ? "deep_read" : paper.triage_state,
      progress_percent: markFinished ? 100 : progressDraft,
      last_position: positionDraft.trim(),
    });
    setNotice(markFinished ? t("reading.markedFinished") : t("reading.progressSaved"));
  }

  async function handleAddRemark(event: FormEvent<HTMLFormElement>, paper: ReadingPaper) {
    event.preventDefault();
    if (!remarkText.trim()) return;
    setNotice("");
    await addRemark.mutateAsync({
      paper_id: paper.id,
      kind: remarkKind,
      anchor: remarkAnchor.trim(),
      text: remarkText.trim(),
    });
    setRemarkAnchor("");
    setRemarkText("");
    setNotice(t("reading.remarkAdded"));
  }

  async function handlePromote(event: FormEvent<HTMLFormElement>, paper: ReadingPaper) {
    event.preventDefault();
    if (!ideaTitle.trim()) return;
    setNotice("");
    await promote.mutateAsync({
      paper_id: paper.id,
      title: ideaTitle.trim(),
      note: ideaNote.trim(),
      relation: ideaRelation,
      anchor_claim_id: paper.relevant_claim_ids[0] ?? null,
    });
    setPromotingId(null);
    setIdeaTitle("");
    setIdeaNote("");
    setNotice(t("reading.promotedNotice"));
  }

  function openPromote(paper: ReadingPaper) {
    setPromotingId(paper.id);
    setIdeaTitle(paper.title);
    setIdeaNote("");
    setIdeaRelation("related");
  }

  return (
    <div className="reading-shell">
      <div className="reading-toolbar">
        <div className="reading-filters" role="group" aria-label={t("reading.filterLabel")}>
          {FILTERS.map((key) => {
            const count =
              key === "all" ? counts.unread + counts.deep_read + counts.finished + counts.skipped : counts[key];
            return (
              <Button
                key={key}
                type="button"
                variant={filter === key ? "primary" : "default"}
                onClick={() => setFilter(key)}
              >
                {t(`reading.filters.${key}`)} ({count})
              </Button>
            );
          })}
        </div>
        <div className="reading-actions">
          <Button type="button" variant="default" onClick={() => setShowSources((open) => !open)}>
            {t("reading.sourcesButton")}
          </Button>
          <Button type="button" variant="primary" onClick={() => setShowIngest((open) => !open)}>
            {t("reading.addPaper")}
          </Button>
        </div>
      </div>

      <label className="search-field">
        <input
          type="search"
          aria-label={t("reading.search")}
          placeholder={t("reading.search")}
          value={query}
          onChange={(event) => setQuery(event.currentTarget.value)}
        />
      </label>

      {notice && (
        <p role="status" className="reading-subtitle">
          {notice}
        </p>
      )}

      {showSources && (
        <section className="reading-form-box" aria-label={t("reading.sourcesHeading")}>
          <h3 className="reading-title">{t("reading.sourcesHeading")}</h3>
          {sources.length > 0 && (
            <ul className="reading-suggestions-list">
              {sources.map((item) => (
                <li key={item.id} className="reading-suggestion-item">
                  <div className="reading-badges">
                    <strong>{item.name}</strong>
                    <Badge tone="neutral">{item.source_type}</Badge>
                    {item.topics.map((topic) => (
                      <Badge key={topic} tone="accent">
                        {topic}
                      </Badge>
                    ))}
                  </div>
                </li>
              ))}
            </ul>
          )}
          <form className="reading-shell" onSubmit={(event) => void handleSaveSource(event)}>
            <div className="reading-field-grid">
              <label className="reading-field">
                {t("reading.sourceName")}
                <input
                  required
                  value={srcName}
                  onChange={(event) => setSrcName(event.currentTarget.value)}
                  placeholder="arXiv math.LO daily"
                />
              </label>
              <div className="reading-field">
                <span>{t("reading.sourceType")}</span>
                <div className="reading-actions" role="group" aria-label={t("reading.sourceType")}>
                  {(["arxiv", "crossref", "local", "manual"] as const).map((kind) => (
                    <Button
                      key={kind}
                      type="button"
                      variant={srcType === kind ? "primary" : "default"}
                      onClick={() => setSrcType(kind)}
                    >
                      {t(`reading.sourceTypes.${kind}`)}
                    </Button>
                  ))}
                </div>
              </div>
              <label className="reading-field">
                {t("reading.topicsLabel")}
                <input
                  value={srcTopics}
                  onChange={(event) => setSrcTopics(event.currentTarget.value)}
                  placeholder="proof search, spectral theory"
                />
              </label>
            </div>
            <div className="reading-actions">
              <Button type="submit" variant="primary" disabled={saveSource.isPending || !srcName.trim()}>
                {t("reading.saveSource")}
              </Button>
            </div>
          </form>
        </section>
      )}

      {showIngest && (
        <form className="reading-form-box" onSubmit={(event) => void handleIngest(event)}>
          <h3 className="reading-title">{t("reading.addPaper")}</h3>
          <div className="reading-field-grid">
            <label className="reading-field">
              {t("reading.paperTitle")}
              <input required value={title} onChange={(event) => setTitle(event.currentTarget.value)} />
            </label>
            <label className="reading-field">
              {t("reading.authors")}
              <input value={authors} onChange={(event) => setAuthors(event.currentTarget.value)} />
            </label>
            <label className="reading-field">
              {t("reading.sourceLabel")}
              <input required value={source} onChange={(event) => setSource(event.currentTarget.value)} />
            </label>
            <label className="reading-field">
              {t("reading.sourceIdLabel")}
              <input
                value={sourceId}
                onChange={(event) => setSourceId(event.currentTarget.value)}
                placeholder="arXiv:2611.09773v1 or doi:10.1234/..."
              />
            </label>
            <label className="reading-field">
              {t("reading.versionLabel")}
              <input value={version} onChange={(event) => setVersion(event.currentTarget.value)} />
            </label>
          </div>
          <label className="reading-field">
            {t("reading.coreClaimLabel")}
            <textarea
              required
              rows={2}
              value={coreClaim}
              onChange={(event) => setCoreClaim(event.currentTarget.value)}
            />
          </label>
          <div className="reading-field-grid">
            <label className="reading-field">
              {t("reading.methodLabel")}
              <input value={methodSummary} onChange={(event) => setMethodSummary(event.currentTarget.value)} />
            </label>
            <label className="reading-field">
              {t("reading.resultLabel")}
              <input value={resultSummary} onChange={(event) => setResultSummary(event.currentTarget.value)} />
            </label>
          </div>
          <div className="reading-actions">
            <Button type="button" variant="default" onClick={() => setShowIngest(false)}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" variant="primary" disabled={ingest.isPending || !title.trim() || !coreClaim.trim()}>
              {t("reading.savePaper")}
            </Button>
          </div>
        </form>
      )}

      {suggestions.length > 0 && (
        <section className="reading-panel" aria-label={t("reading.suggestionsHeading")}>
          <h3 className="reading-title">{t("reading.suggestionsHeading")}</h3>
          <ul className="reading-suggestions-list">
            {suggestions.map((item) => (
              <li key={item.id} className="reading-suggestion-item">
                <div className="reading-badges">
                  <Badge tone={item.kind === "revisit_passage" ? "accent" : "review"}>
                    {t(`reading.suggestionKinds.${item.kind}`)}
                  </Badge>
                  <strong>{item.paper_title}</strong>
                  <Badge tone="neutral">{item.anchor}</Badge>
                </div>
                <p className="reading-body">{item.reason}</p>
                <div className="reading-actions">
                  <Button
                    type="button"
                    variant="default"
                    onClick={() => {
                      setFilter("all");
                      setActivePaperId(item.paper_id);
                    }}
                  >
                    {t("reading.openSuggestion")}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {reading.isError ? (
        <LoadError
          message={t("reading.loadFailed")}
          onRetry={() => void reading.refetch()}
          retrying={reading.isFetching}
        />
      ) : reading.isPending ? (
        <LoadingRegion label={t("common.loading")}>
          <p className="reading-subtitle">{t("common.loading")}</p>
        </LoadingRegion>
      ) : activePaper ? (
        <section className="reading-panel" aria-label={t("reading.deepReadHeading")}>
          <div className="reading-card-head">
            <div>
              <h3 className="reading-title">{activePaper.title}</h3>
              <p className="reading-subtitle">
                {[activePaper.authors, activePaper.source, activePaper.source_id, activePaper.version]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            </div>
            <div className="reading-actions">
              <Button type="button" variant="default" onClick={() => setActivePaperId("")}>
                {t("reading.backToFeed")}
              </Button>
              <a className="button" href={destinationHref("chat", "")}>
                {t("reading.askAgent")}
              </a>
              <Button type="button" variant="primary" onClick={() => openPromote(activePaper)}>
                {t("reading.promoteToIdea")}
              </Button>
            </div>
          </div>

          <div className="reading-badges">
            <Badge tone="neutral">{t(`reading.filters.${activePaper.triage_state}`)}</Badge>
            {activePaper.duplicate_sources.length > 1 && (
              <Badge tone="accent">
                {t("reading.groupedSources", { count: activePaper.duplicate_sources.length })}
              </Badge>
            )}
            {activePaper.relevance_score > 0 && (
              <Badge tone="ok">{t("reading.relevanceBadge", { score: activePaper.relevance_score })}</Badge>
            )}
          </div>

          <div className="reading-block">
            <h4 className="reading-block-label">{t("reading.paperClaimHeading")}</h4>
            <p className="reading-body">{activePaper.core_claim}</p>
            {activePaper.method_summary && (
              <p className="reading-subtitle">
                {t("reading.methodPrefix")}: {activePaper.method_summary}
              </p>
            )}
            {activePaper.result_summary && (
              <p className="reading-subtitle">
                {t("reading.resultPrefix")}: {activePaper.result_summary}
              </p>
            )}
          </div>

          <div className="reading-block">
            <h4 className="reading-block-label">{t("reading.progressHeading")}</h4>
            <div className="reading-progress-row">
              <label className="reading-field">
                {t("reading.progressPercentLabel", { percent: progressDraft })}
                <input
                  type="range"
                  min={0}
                  max={100}
                  step={5}
                  value={progressDraft}
                  onChange={(event) => setProgressDraft(Number(event.currentTarget.value))}
                />
              </label>
              <label className="reading-field">
                {t("reading.lastPositionLabel")}
                <input
                  value={positionDraft}
                  onChange={(event) => setPositionDraft(event.currentTarget.value)}
                  placeholder="Section 3, p. 7"
                />
              </label>
              <Button
                type="button"
                variant="default"
                disabled={triage.isPending}
                onClick={() => void handleSaveProgress(activePaper, false)}
              >
                {t("reading.saveProgress")}
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={triage.isPending}
                onClick={() => void handleSaveProgress(activePaper, true)}
              >
                {t("reading.markFinished")}
              </Button>
            </div>
          </div>

          <div className="reading-block">
            <h4 className="reading-block-label">{t("reading.remarksHeading")}</h4>
            <p className="reading-subtitle">{t("reading.localPrivacyNote")}</p>
            {activePaper.remarks.length > 0 && (
              <ul className="reading-remarks-list">
                {activePaper.remarks.map((remark) => (
                  <li key={remark.id} className="reading-remark-item">
                    <div className="reading-badges">
                      <Badge tone="review">{t(`reading.remarkKinds.${remark.kind}`)}</Badge>
                      {remark.anchor && <Badge tone="neutral">{remark.anchor}</Badge>}
                    </div>
                    <p className="reading-body">{remark.text}</p>
                  </li>
                ))}
              </ul>
            )}
            <form className="reading-shell" onSubmit={(event) => void handleAddRemark(event, activePaper)}>
              <div className="reading-field-grid">
                <div className="reading-field">
                  <span>{t("reading.remarkKindLabel")}</span>
                  <div className="reading-actions" role="group" aria-label={t("reading.remarkKindLabel")}>
                    {(["remark", "highlight", "discussion"] as const).map((kind) => (
                      <Button
                        key={kind}
                        type="button"
                        variant={remarkKind === kind ? "primary" : "default"}
                        onClick={() => setRemarkKind(kind)}
                      >
                        {t(`reading.remarkKinds.${kind}`)}
                      </Button>
                    ))}
                  </div>
                </div>
                <label className="reading-field">
                  {t("reading.remarkAnchorLabel")}
                  <input
                    value={remarkAnchor}
                    onChange={(event) => setRemarkAnchor(event.currentTarget.value)}
                    placeholder="Theorem 2.1, p. 5"
                  />
                </label>
              </div>
              <label className="reading-field">
                {t("reading.remarkTextLabel")}
                <textarea
                  required
                  rows={2}
                  value={remarkText}
                  onChange={(event) => setRemarkText(event.currentTarget.value)}
                />
              </label>
              <div className="reading-actions">
                <Button type="submit" variant="default" disabled={addRemark.isPending || !remarkText.trim()}>
                  {t("reading.addRemark")}
                </Button>
              </div>
            </form>
          </div>

          <div className="reading-block">
            <h4 className="reading-block-label">{t("reading.linkedIdeasHeading")}</h4>
            {activePaper.linked_ideas.length === 0 ? (
              <p className="reading-subtitle">{t("reading.noLinkedIdeas")}</p>
            ) : (
              <ul className="reading-ideas-list">
                {activePaper.linked_ideas.map((idea) => (
                  <li key={idea.idea_id} className="reading-idea-item">
                    <div className="reading-badges">
                      <Badge tone="ok">{t("reading.proposedIdeaBadge")}</Badge>
                      <strong>{idea.title}</strong>
                    </div>
                    <div className="reading-actions">
                      {idea.anchor_claim_id && onOpenClaim ? (
                        <Button type="button" variant="default" onClick={() => onOpenClaim(idea.anchor_claim_id!)}>
                          {t("reading.openOnGraph")}
                        </Button>
                      ) : (
                        <a className="reading-link" href={destinationHref("claims", idea.anchor_claim_id ?? "")}>
                          {t("reading.openOnGraph")}
                        </a>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {promotingId === activePaper.id && (
            <form className="reading-form-box" onSubmit={(event) => void handlePromote(event, activePaper)}>
              <h4 className="reading-title">{t("reading.promoteHeading")}</h4>
              <label className="reading-field">
                {t("reading.ideaTitleLabel")}
                <input required value={ideaTitle} onChange={(event) => setIdeaTitle(event.currentTarget.value)} />
              </label>
              <label className="reading-field">
                {t("reading.ideaNoteLabel")}
                <textarea rows={2} value={ideaNote} onChange={(event) => setIdeaNote(event.currentTarget.value)} />
              </label>
              <div className="reading-actions">
                <Button type="button" variant="default" onClick={() => setPromotingId(null)}>
                  {t("common.cancel")}
                </Button>
                <Button type="submit" variant="primary" disabled={promote.isPending || !ideaTitle.trim()}>
                  {t("reading.confirmPromote")}
                </Button>
              </div>
            </form>
          )}
        </section>
      ) : papers.length === 0 ? (
        <Empty>{t("reading.empty")}</Empty>
      ) : (
        <ol className="reading-feed" aria-label={t("reading.feedLabel")}>
          {papers.map((paper) => (
            <li key={paper.id} className="reading-card">
              <div className="reading-card-head">
                <div>
                  <h3 className="reading-title">{paper.title}</h3>
                  <p className="reading-subtitle">
                    {[paper.authors, paper.source, paper.source_id, paper.version].filter(Boolean).join(" · ")}
                  </p>
                </div>
                <div className="reading-badges">
                  <Badge tone="neutral">{t(`reading.filters.${paper.triage_state}`)}</Badge>
                  {paper.progress_percent > 0 && <Badge tone="accent">{paper.progress_percent}%</Badge>}
                  {paper.duplicate_sources.length > 1 && (
                    <Badge tone="accent">
                      {t("reading.groupedSources", { count: paper.duplicate_sources.length })}
                    </Badge>
                  )}
                  {paper.relevance_score > 0 && (
                    <Badge tone="ok">{t("reading.relevanceBadge", { score: paper.relevance_score })}</Badge>
                  )}
                </div>
              </div>

              <div className="reading-block">
                <span className="reading-block-label">{t("reading.paperClaimHeading")}</span>
                <p className="reading-body">{paper.core_claim}</p>
              </div>

              {paper.relevance_reason && <p className="reading-subtitle">{paper.relevance_reason}</p>}
              {paper.last_position && (
                <p className="reading-subtitle">
                  {t("reading.savedPositionSummary", { position: paper.last_position })}
                </p>
              )}

              <div className="reading-actions">
                <Button
                  type="button"
                  variant="default"
                  disabled={triage.isPending}
                  onClick={() => void triage.mutateAsync({ paper_id: paper.id, triage_state: "skipped" })}
                >
                  {t("reading.skip")}
                </Button>
                <Button
                  type="button"
                  variant="default"
                  disabled={triage.isPending}
                  onClick={() => {
                    if (paper.triage_state !== "deep_read") {
                      void triage.mutateAsync({ paper_id: paper.id, triage_state: "deep_read" });
                    }
                    setActivePaperId(paper.id);
                  }}
                >
                  {paper.triage_state === "deep_read" ? t("reading.openDeepRead") : t("reading.saveDeepRead")}
                </Button>
                <a className="button" href={destinationHref("chat", "")}>
                  {t("reading.askAgent")}
                </a>
                <Button type="button" variant="primary" onClick={() => openPromote(paper)}>
                  {t("reading.promoteToIdea")}
                </Button>
              </div>

              {promotingId === paper.id && (
                <form className="reading-form-box" onSubmit={(event) => void handlePromote(event, paper)}>
                  <h4 className="reading-title">{t("reading.promoteHeading")}</h4>
                  <label className="reading-field">
                    {t("reading.ideaTitleLabel")}
                    <input required value={ideaTitle} onChange={(event) => setIdeaTitle(event.currentTarget.value)} />
                  </label>
                  <label className="reading-field">
                    {t("reading.ideaNoteLabel")}
                    <textarea rows={2} value={ideaNote} onChange={(event) => setIdeaNote(event.currentTarget.value)} />
                  </label>
                  <div className="reading-actions">
                    <Button type="button" variant="default" onClick={() => setPromotingId(null)}>
                      {t("common.cancel")}
                    </Button>
                    <Button type="submit" variant="primary" disabled={promote.isPending || !ideaTitle.trim()}>
                      {t("reading.confirmPromote")}
                    </Button>
                  </div>
                </form>
              )}

              {paper.linked_ideas.length > 0 && (
                <div className="reading-badges">
                  <Badge tone="ok">{t("reading.proposedIdeaBadge")}</Badge>
                  {paper.linked_ideas.map((idea) => (
                    <a
                      key={idea.idea_id}
                      className="reading-link"
                      href={destinationHref("claims", idea.anchor_claim_id ?? "")}
                    >
                      {idea.title}
                    </a>
                  ))}
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
