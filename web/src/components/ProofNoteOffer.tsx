import { Button } from "../ui/Button";
import type { TFunction } from "i18next";
import { Fragment, useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { api, ApiError, type Claim } from "../api/client";
import { readResearchOffer, researchIssuesPath, type InputPin, type ResearchDirection } from "../api/squadRuns";
import { proposeResearchIssue, type ResearchIssueProposal, type Squad } from "../api/teamSquads";
import { workspaceId as isUuid } from "../api/workspaceEvents";
import { domainOption } from "../workbench/domains";
import { Picker } from "./FloatingControls";
import { TechnicalDetails } from "./TechnicalDetails";

type ProofNote = { claim_id: string; node_id: string; draft_revision: string };
type Direction = {
  title: string;
  deliverable: string;
  acceptance_criteria: string;
  required_capabilities: string[];
} & ({ proof_note: ProofNote } | { question: string; claim_id?: string });
type OfferSource =
  | { kind: "note"; note: ProofNote; onReload: () => void }
  | {
      kind: "inline";
      claims: readonly Claim[];
      initialClaim?: string;
      proposerSquads?: readonly Squad[];
      onCancel: () => void;
      onRecorded: (id: string) => void;
    };
type SelectedFile = Pick<InputPin, "reference_id" | "sha256"> & { path: string };
type SourceObservations = {
  source_id: string | null;
  revision: string | null;
  status: "inactive" | "unavailable" | "available";
  files: (Omit<SelectedFile, "sha256"> & { status: string; sha256: string | null })[];
};
type Preview = { direction: Direction; question: string; offerId: string; files: SelectedFile[] };

type PendingOffer = { id: string; expires: number };
type RecordedOffer = { id: string; direction?: Pick<Direction, "title"> };
const PENDING_CHANGED = "trellin-pending-offers-changed";
const RETENTION_MS = 24 * 60 * 60 * 1000;
const MAX_FILES = 16;
const SOURCE_OBSERVATIONS = "/api/source-observations?view=work-inputs";

function claimPickerOptions(claims: readonly Claim[], t: TFunction) {
  const labels = new Map<string, number>();
  const references = new Map<string, number>();
  const choices = claims.map(({ id, title, domain }) => {
    const label = title?.trim() || t("sidebar.untitled");
    const key = label.toLocaleLowerCase();
    const short = id.slice(-8).toUpperCase();
    const reference = key + "\0" + short;
    labels.set(key, (labels.get(key) ?? 0) + 1);
    references.set(reference, (references.get(reference) ?? 0) + 1);
    return { id, label, key, short, reference, domain };
  });
  return choices.map(({ id, label, key, short, reference, domain }) => ({
    id,
    ...domainOption(t, domain),
    label: labels.get(key) === 1 ? label : label + " · " + (references.get(reference) === 1 ? short : id),
  }));
}

function pinnableFiles(observations: SourceObservations | undefined, workspace: string) {
  if (observations?.status !== "available" || observations.source_id !== workspace || !isUuid(observations.revision)) {
    return undefined;
  }
  return observations.files.flatMap(({ reference_id, path, status, sha256 }): SelectedFile[] =>
    isUuid(reference_id) &&
    ["available", "unchanged", "changed"].includes(status) &&
    typeof sha256 === "string" &&
    /^[0-9a-f]{64}$/u.test(sha256)
      ? [{ reference_id, path, sha256 }]
      : [],
  );
}

function pendingOffers(workspace: string): PendingOffer[] {
  try {
    const rows: unknown = JSON.parse(sessionStorage.getItem("trellin-pending-offers-" + workspace) ?? "[]");
    const now = Date.now();
    return Array.isArray(rows)
      ? rows.filter(
          (row) =>
            isUuid(row?.id) &&
            Number.isSafeInteger(row.expires) &&
            row.expires > now &&
            row.expires <= now + RETENTION_MS,
        )
      : [];
  } catch {
    return [];
  }
}

// The tab keeps only the workspace, opaque receipt IDs and their expiry. Never
// store the login token, note, revision, form contents or a digest of those contents.
function savePending(workspace: string, rows: PendingOffer[]) {
  try {
    const key = "trellin-pending-offers-" + workspace;
    if (rows.length) sessionStorage.setItem(key, JSON.stringify(rows));
    else sessionStorage.removeItem(key);
    window.dispatchEvent(new Event(PENDING_CHANGED));
  } catch {
    // When tab storage is unavailable the active preview can still retry its own ID.
  }
}

function rememberPending(workspace: string, id: string) {
  const rows = pendingOffers(workspace);
  if (!rows.some((row) => row.id === id)) savePending(workspace, [...rows, { id, expires: Date.now() + RETENTION_MS }]);
}

function forgetPending(workspace: string, ids: string[]) {
  savePending(
    workspace,
    pendingOffers(workspace).filter((row) => !ids.includes(row.id)),
  );
}

function OfferReceipt({ id, title }: { id: string; title?: string }) {
  const { t } = useTranslation();
  return (
    <p role="status">
      {t("proofOffer.saved")}{" "}
      <a href={`#agent-work/research-issues/offer/${encodeURIComponent(id)}`}>
        {title ? t("proofOffer.openNamedWork", { title }) : t("proofOffer.openWork")}
      </a>
    </p>
  );
}

export function OfferRecovery({ session, workspace }: { session: string; workspace: string }) {
  const { t } = useTranslation();
  const [rows, setRows] = useState(() => pendingOffers(workspace));
  const [found, setFound] = useState<RecordedOffer[]>([]);
  const [outcome, setOutcome] = useState<"missing" | "unavailable">();
  const [busy, setBusy] = useState(false);
  const checking = useRef<AbortController | null>(null);
  useEffect(() => () => checking.current?.abort(), [session, workspace]);
  useEffect(() => {
    const refresh = () => setRows(pendingOffers(workspace));
    savePending(workspace, pendingOffers(workspace));
    window.addEventListener(PENDING_CHANGED, refresh);
    return () => window.removeEventListener(PENDING_CHANGED, refresh);
  }, [workspace]);
  useEffect(() => {
    if (!rows.length) return;
    const nextExpiry = Math.min(...rows.map((row) => row.expires));
    const timer = window.setTimeout(
      () => savePending(workspace, pendingOffers(workspace)),
      Math.max(0, nextExpiry - Date.now()),
    );
    return () => window.clearTimeout(timer);
  }, [workspace, rows]);

  async function check() {
    if (checking.current) return;
    const expected = pendingOffers(workspace);
    if (!expected.length) return;
    const request = new AbortController();
    checking.current = request;
    setBusy(true);
    setOutcome(undefined);
    const matches: RecordedOffer[] = [];
    let outcome: "missing" | "unavailable" | undefined;
    try {
      for (const { id } of expected) {
        try {
          const { direction } = await readResearchOffer(session, workspace, id, request.signal);
          matches.push({ id, direction: { title: direction.title } });
        } catch (error) {
          if (error instanceof ApiError && error.code === "research_issue.not_found") {
            outcome = "missing";
          } else {
            outcome = "unavailable";
            break;
          }
        }
      }
      if (!request.signal.aborted) {
        if (matches.length) {
          setFound((previous) => [...new Map([...previous, ...matches].map((item) => [item.id, item])).values()]);
        }
        setOutcome(outcome);
      }
    } finally {
      checking.current = null;
      if (!request.signal.aborted) setBusy(false);
    }
  }

  // Only consume receipts seen by this mounted, authorized reader. A late read
  // from a closed project cannot erase a pending receipt in another view.
  useEffect(() => {
    if (found.length)
      forgetPending(
        workspace,
        found.map(({ id }) => id),
      );
  }, [found, workspace]);

  if (!rows.length && !found.length) return null;
  return (
    <section className="workbench-map-status" aria-label={t("proofOffer.recovery.title")}>
      {rows.length > 0 && (
        <Button unstyled type="button" className="button" disabled={busy} onClick={() => void check()}>
          {t("proofOffer.recovery.check")}
        </Button>
      )}
      {found.map(({ id, direction }) => (
        <OfferReceipt key={id} id={id} title={direction?.title} />
      ))}
      {rows.length > 0 && outcome && <p role="status">{t(`proofOffer.recovery.${outcome}`)}</p>}
    </section>
  );
}

function errorLabel(error: unknown) {
  if (!(error instanceof ApiError)) return "failed";
  switch (error.code) {
    case "research_issue.source_unavailable":
    case "research_issue.stale":
    case "research_issue.not_found":
      return "reload";
    case "research_issue.storage_unavailable":
      return "upgrade";
    case "research_issue.input_changed":
      return "inputChanged";
    case "research_issue.input_unavailable":
      return "inputUnavailable";
    case "research_issue.invalid":
      return "invalid";
    case "idempotency.conflict":
      return "conflict";
    default:
      return error.status === 401 || error.status === 403 ? "denied" : "failed";
  }
}

export function ProofNoteOffer({
  session,
  workspace,
  note,
  onReload,
}: {
  session: string;
  workspace: string;
  note: ProofNote;
  onReload: () => void;
}) {
  return <ResearchIssueOfferForm session={session} workspace={workspace} source={{ kind: "note", note, onReload }} />;
}

export function ResearchIssueOfferForm({
  session,
  workspace,
  source,
}: {
  session: string;
  workspace: string;
  source: OfferSource;
}) {
  const { t } = useTranslation();
  const inline = source.kind === "inline";
  const [open, setOpen] = useState(inline);
  const [claimId, setClaimId] = useState(inline ? (source.initialClaim ?? "") : "");
  const titleField = useRef<HTMLInputElement>(null);
  const questionField = useRef<HTMLTextAreaElement>(null);
  const deliverableField = useRef<HTMLTextAreaElement>(null);
  const acceptanceField = useRef<HTMLTextAreaElement>(null);
  const previewRegion = useRef<HTMLElement>(null);
  const [preview, setPreview] = useState<Preview>();
  const [receipt, setReceipt] = useState<string>();
  const [failure, setFailure] = useState<ReturnType<typeof errorLabel>>();
  const [busy, setBusy] = useState(false);
  const proposerSquads = source.kind === "inline" ? (source.proposerSquads ?? []) : [];
  const [proposerSquadId, setProposerSquadId] = useState("");
  const [proposerPrompt, setProposerPrompt] = useState("");
  const [proposing, setProposing] = useState(false);
  const [proposalNote, setProposalNote] = useState<ResearchIssueProposal>();
  const [proposalError, setProposalError] = useState<string>();
  const [filesOpen, setFilesOpen] = useState(false);
  const [requireFileSelection, setRequireFileSelection] = useState(false);
  const [selectedFiles, setSelectedFiles] = useState<SelectedFile[]>([]);
  const [observations, setObservations] = useState<SourceObservations | null>();
  const [filesRefresh, setFilesRefresh] = useState(0);
  const pending = useRef(false);
  const ambiguous = useRef(false);
  const endpoint = researchIssuesPath(workspace);
  const files = pinnableFiles(observations ?? undefined, workspace);
  const options = files?.filter(
    (file) => !selectedFiles.some((selected) => selected.reference_id === file.reference_id),
  );
  const needsReselection =
    failure === "inputChanged" ||
    failure === "inputUnavailable" ||
    (failure === "denied" && Boolean(preview?.files.length));
  const waitingForSelection = requireFileSelection && selectedFiles.length === 0;
  const claimChoices = source.kind === "inline" ? claimPickerOptions(source.claims, t) : [];
  const associatedClaim = claimChoices.find(({ id }) => id === claimId);
  const unavailableClaim = Boolean(claimId && !associatedClaim);
  const scopeLabel =
    associatedClaim?.label ??
    t(unavailableClaim ? "researchIssueCreate.claimUnavailable" : "researchIssueCreate.project");
  const onRecorded = source.kind === "inline" ? source.onRecorded : undefined;
  useEffect(() => {
    if (!receipt) return;
    forgetPending(workspace, [receipt]);
    onRecorded?.(receipt);
  }, [receipt, workspace, onRecorded]);
  useEffect(() => {
    if (inline) (preview ? previewRegion.current : titleField.current)?.focus();
  }, [inline, preview]);
  useEffect(() => {
    if (!open || !filesOpen || preview || receipt || !isUuid(workspace)) return;
    const controller = new AbortController();
    setObservations(undefined);
    void api<SourceObservations>(session, SOURCE_OBSERVATIONS, { signal: controller.signal }).then(
      (latest) => {
        if (!controller.signal.aborted) setObservations(latest);
      },
      () => {
        if (!controller.signal.aborted) setObservations(null);
      },
    );
    return () => controller.abort();
  }, [open, filesOpen, filesRefresh, preview, receipt, session, workspace]);

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      pending.current ||
      preview ||
      receipt ||
      unavailableClaim ||
      (!inline && failure === "reload") ||
      needsReselection ||
      waitingForSelection
    )
      return;
    const fields = new FormData(event.currentTarget);
    const field = (name: string) => String(fields.get(name) ?? "").trim();
    const question = field("question");
    const direction: Direction = {
      title: field("title"),
      deliverable: field("deliverable"),
      acceptance_criteria: field("acceptance"),
      required_capabilities: (field("capabilities") || (inline ? "work.read" : ""))
        .split(/[,\s]+/u)
        .filter(Boolean)
        .sort(),
      ...(source.kind === "note"
        ? { proof_note: source.note }
        : { question, ...(claimId ? { claim_id: claimId } : {}) }),
    };
    pending.current = true;
    setBusy(true);
    setFailure(undefined);
    try {
      if (selectedFiles.length > 0) {
        const latest = await api<SourceObservations>(session, SOURCE_OBSERVATIONS).catch(() => undefined);
        const current = pinnableFiles(latest, workspace);
        if (!current) {
          setFailure("inputUnavailable");
          return;
        }
        if (
          !selectedFiles.every(({ reference_id, path, sha256 }) =>
            current.some((file) => file.reference_id === reference_id && file.path === path && file.sha256 === sha256),
          )
        ) {
          setFailure("inputChanged");
          return;
        }
      }
      const { draft } = await api<{ draft: ResearchDirection }>(session, endpoint + "/preview", { data: direction });
      const matchesSource =
        source.kind === "note"
          ? draft.proof_note?.claim_id === source.note.claim_id &&
            draft.proof_note.node_id === source.note.node_id &&
            draft.proof_note.draft_revision === source.note.draft_revision
          : !draft.proof_note && draft.claim_id === (claimId || null) && draft.question === question;
      if (!matchesSource) {
        setFailure("reload");
        return;
      }
      ambiguous.current = false;
      setRequireFileSelection(false);
      setPreview({ direction, question: draft.question, offerId: crypto.randomUUID(), files: selectedFiles });
    } catch (error) {
      setFailure(errorLabel(error));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function offer() {
    if (pending.current || !preview || receipt || needsReselection || unavailableClaim) return;
    pending.current = true;
    setBusy(true);
    setFailure(undefined);
    try {
      rememberPending(workspace, preview.offerId);
      const inputs = preview.files.map(({ reference_id, sha256 }) => ({ reference_id, sha256 }));
      const { issue } = await api<{ issue: { id: string } }>(session, endpoint, {
        data: { direction: preview.direction, ...(inputs.length ? { inputs } : {}) },
        idempotencyKey: preview.offerId,
      });
      if (issue.id !== preview.offerId) throw new Error();
      setReceipt(issue.id);
    } catch (error) {
      const label = errorLabel(error);
      if (label === "failed") ambiguous.current = true;
      if (!ambiguous.current) forgetPending(workspace, [preview.offerId]);
      setFailure(label);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  function reset() {
    setPreview(undefined);
    setFailure(undefined);
    setReceipt(undefined);
    setFilesOpen(false);
    setRequireFileSelection(false);
    setSelectedFiles([]);
    if (source.kind === "inline") source.onCancel();
    else setOpen(false);
  }

  function reselectFiles() {
    setPreview(undefined);
    setFailure(undefined);
    setSelectedFiles([]);
    setFilesOpen(true);
    setRequireFileSelection(true);
    setFilesRefresh((count) => count + 1);
  }

  function selectFile(id: string) {
    const file = options?.find(({ reference_id }) => reference_id === id);
    if (file && selectedFiles.length < MAX_FILES && !pending.current) setSelectedFiles([...selectedFiles, file]);
  }

  const uncertain = Boolean(preview && failure === "failed");
  const otherPending = preview && pendingOffers(workspace).some((row) => row.id !== preview.offerId);

  if (!open) {
    return (
      <Button unstyled type="button" className="button" onClick={() => setOpen(true)}>
        {t("proofOffer.open")}
      </Button>
    );
  }

  if (receipt) {
    if (inline) return <OfferReceipt id={receipt} title={preview?.direction.title} />;
    return (
      <div className="stack">
        <OfferReceipt id={receipt} title={preview?.direction.title} />
        <Button
          unstyled
          type="button"
          className="button"
          onClick={() => {
            setReceipt(undefined);
            setPreview(undefined);
            setFailure(undefined);
            setFilesOpen(false);
            setSelectedFiles([]);
          }}
        >
          {t("proofOffer.another")}
        </Button>
      </div>
    );
  }

  const stale = !inline && failure === "reload";
  const capabilities = (
    <>
      <label>
        {t("proofOffer.capabilities")}
        <input
          name="capabilities"
          required={!inline}
          maxLength={1055}
          defaultValue={inline ? "work.read" : undefined}
        />
      </label>
      <span className="inline-note">{t("proofOffer.capabilityHint")}</span>
    </>
  );
  const activeProposerSquad = proposerSquadId || proposerSquads[0]?.id || "";

  async function draftWithProposer() {
    if (!activeProposerSquad || !proposerPrompt.trim() || proposing || busy || preview) return;
    setProposing(true);
    setProposalError(undefined);
    try {
      const proposal = await proposeResearchIssue(session, {
        squad_id: activeProposerSquad,
        prompt: proposerPrompt.trim(),
        ...(claimId ? { claim_id: claimId } : {}),
      });
      if (titleField.current) titleField.current.value = proposal.title;
      if (questionField.current) questionField.current.value = proposal.question;
      if (deliverableField.current) deliverableField.current.value = proposal.deliverable;
      if (acceptanceField.current) acceptanceField.current.value = proposal.acceptance_criteria;
      setProposalNote(proposal);
      titleField.current?.focus();
    } catch (error) {
      const code = error instanceof ApiError ? (error.code ?? error.message) : "";
      setProposalError(code.startsWith("team_squads.") ? code.slice(12) : "proposal_failed");
    } finally {
      setProposing(false);
    }
  }

  return (
    <form
      className="decision"
      aria-label={t(inline ? "researchIssueCreate.new" : "proofOffer.open")}
      onSubmit={(event) => void prepare(event)}
    >
      {inline && proposerSquads.length > 0 && !preview && (
        <section className="stack" aria-label={t("researchIssueCreate.proposer.title")}>
          <details open>
            <summary>{t("researchIssueCreate.proposer.title")}</summary>
            <div className="stack">
              <label>
                {t("researchIssueCreate.proposer.squad")}
                {/* trellin-native: Form field inside the proposal workflow; preserve native keyboard navigation and label semantics. */}
                <select
                  value={activeProposerSquad}
                  onChange={(event) => setProposerSquadId(event.target.value)}
                  disabled={proposing || busy}
                >
                  {proposerSquads.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {t("researchIssueCreate.proposer.prompt")}
                <textarea
                  rows={2}
                  value={proposerPrompt}
                  onChange={(event) => setProposerPrompt(event.target.value)}
                  placeholder={t("researchIssueCreate.proposer.placeholder")}
                  disabled={proposing || busy}
                />
              </label>
              <div className="project-entry-buttons">
                <Button
                  unstyled
                  type="button"
                  className="button"
                  disabled={proposing || busy || !proposerPrompt.trim()}
                  onClick={() => void draftWithProposer()}
                >
                  {t(proposing ? "researchIssueCreate.proposer.drafting" : "researchIssueCreate.proposer.draft")}
                </Button>
              </div>
              {proposalError && (
                <p role="alert">
                  {t(`teamSquads.errors.${proposalError}`, {
                    defaultValue: t("teamSquads.errors.proposal_failed"),
                  })}
                </p>
              )}
              {proposalNote && (
                <p role="status" className="inline-note">
                  {t("researchIssueCreate.proposer.drafted", {
                    agent: proposalNote.proposer_name,
                    rationale: proposalNote.rationale,
                  })}
                </p>
              )}
            </div>
          </details>
        </section>
      )}
      <fieldset disabled={busy || Boolean(preview)} className="stack">
        <legend>{t("proofOffer.direction")}</legend>
        <label>
          {t(inline ? "researchIssueCreate.title" : "proofOffer.title")}
          <input name="title" required maxLength={160} ref={titleField} />
        </label>
        {source.kind === "inline" && (
          <>
            <label>
              {t("researchIssueCreate.question")}
              <textarea name="question" required maxLength={6000} rows={3} ref={questionField} />
            </label>
            {(source.claims.length > 0 || claimId) && (
              <Picker
                label={t("researchIssueCreate.linkClaim")}
                trigger={scopeLabel}
                triggerClassName="button"
                disabled={busy || Boolean(preview)}
                searchLabel={t("sidebar.search")}
                emptyLabel={t("sidebar.noMatch")}
                value={claimId || "project"}
                groups={[
                  {
                    options: [{ id: "project", label: t("researchIssueCreate.project") }, ...claimChoices],
                  },
                ]}
                onSelect={(id) => setClaimId(id === "project" ? "" : id)}
              />
            )}
          </>
        )}
        <label>
          {t("proofOffer.deliverable")}
          <textarea
            name="deliverable"
            required
            maxLength={2000}
            rows={2}
            ref={deliverableField}
            defaultValue={inline ? t("researchIssueCreate.deliveryDefault") : undefined}
          />
        </label>
        <label>
          {t("proofOffer.acceptance")}
          <textarea
            name="acceptance"
            required
            maxLength={4000}
            rows={2}
            ref={acceptanceField}
            defaultValue={inline ? t("researchIssueCreate.criteriaDefault") : undefined}
          />
        </label>
        {inline ? (
          <TechnicalDetails summary={t("researchIssueCreate.capabilities")}>{capabilities}</TechnicalDetails>
        ) : (
          capabilities
        )}
      </fieldset>
      {!preview && !stale && (
        <fieldset className="stack" aria-label={t("proofOffer.files.label")} disabled={busy || needsReselection}>
          <Button
            unstyled
            type="button"
            className="button"
            aria-expanded={filesOpen}
            onClick={() => setFilesOpen(!filesOpen)}
          >
            {t(filesOpen ? "proofOffer.files.hide" : "proofOffer.files.open")}
          </Button>
          {filesOpen && (
            <>
              <p className="inline-note">{t("proofOffer.files.hint")}</p>
              {waitingForSelection && <p className="inline-note">{t("proofOffer.files.selectionRequired")}</p>}
              {observations === undefined ? (
                <p className="inline-note" role="status">
                  {t("proofOffer.files.loading")}
                </p>
              ) : files === undefined ? (
                <p className="inline-note" role="status">
                  {t(
                    observations?.status === "inactive" ? "proofOffer.files.inactive" : "proofOffer.files.unavailable",
                  )}
                </p>
              ) : files.length === 0 ? (
                <p className="inline-note" role="status">
                  {t("proofOffer.files.empty")}
                </p>
              ) : (
                <label>
                  {t("proofOffer.files.add")}
                  {/* trellin-native: Resettable add-file dropdown with native keyboard type-ahead and immediate change dispatch. */}
                  <select
                    value=""
                    disabled={!options?.length || selectedFiles.length >= MAX_FILES}
                    onChange={({ currentTarget }) => selectFile(currentTarget.value)}
                  >
                    <option value="">{t("proofOffer.files.placeholder")}</option>
                    {options?.map(({ reference_id, path }) => (
                      <option key={reference_id} value={reference_id}>
                        {path}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {selectedFiles.length >= MAX_FILES && <p className="inline-note">{t("proofOffer.files.limit")}</p>}
              {selectedFiles.length > 0 && (
                <ul className="stack">
                  {selectedFiles.map(({ reference_id, path }) => (
                    <li key={reference_id} className="row">
                      <span>{path}</span>
                      <Button
                        unstyled
                        type="button"
                        className="button"
                        aria-label={t("proofOffer.files.removeFile", { path })}
                        onClick={() =>
                          setSelectedFiles((previous) => previous.filter((file) => file.reference_id !== reference_id))
                        }
                      >
                        {t("proofOffer.files.remove")}
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
              {observations !== undefined && (
                <Button unstyled type="button" className="button" onClick={() => setFilesRefresh((count) => count + 1)}>
                  {t("proofOffer.files.refresh")}
                </Button>
              )}
            </>
          )}
        </fieldset>
      )}
      {preview && (
        <section
          className="stack"
          aria-label={t("proofOffer.preview")}
          ref={previewRegion}
          tabIndex={inline ? -1 : undefined}
        >
          <h3>{t(inline ? "researchIssueCreate.question" : "proofOffer.question")}</h3>
          <p className="inline-note">{preview.question}</p>
          {inline && (
            <dl className="facts">
              <dt>{t("researchIssueCreate.scope")}</dt>
              <dd>{scopeLabel}</dd>
            </dl>
          )}
          <p className="inline-note">{t("proofOffer.effect")}</p>
          {preview.files.length > 0 && (
            <div className="stack">
              <h4>{t("proofOffer.files.preview")}</h4>
              <p className="inline-note">{t("proofOffer.files.fixedVersions")}</p>
              <ul>
                {preview.files.map(({ reference_id, path }) => (
                  <li key={reference_id}>{path}</li>
                ))}
              </ul>
              <TechnicalDetails>
                <dl className="facts">
                  {preview.files.map(({ reference_id, path, sha256 }) => (
                    <Fragment key={reference_id}>
                      <dt>{path}</dt>
                      <dd className="mono">{sha256}</dd>
                    </Fragment>
                  ))}
                </dl>
              </TechnicalDetails>
            </div>
          )}
          {otherPending && <p className="inline-note">{t("proofOffer.recovery.separate")}</p>}
        </section>
      )}
      {failure && (
        <p role="alert">
          {t(inline && failure === "reload" ? "researchIssueCreate.scopeChanged" : `proofOffer.errors.${failure}`)}
        </p>
      )}
      {unavailableClaim && <p role="alert">{t("researchIssueCreate.reselectClaim")}</p>}
      <div className="row">
        {stale && source.kind === "note" && (
          <Button unstyled type="button" className="button" onClick={source.onReload}>
            {t("proofOffer.reload")}
          </Button>
        )}
        {needsReselection && (
          <Button unstyled type="button" className="button" disabled={busy} onClick={reselectFiles}>
            {t("proofOffer.files.reselect")}
          </Button>
        )}
        {!preview && !stale && !needsReselection && (
          <Button
            unstyled
            type="submit"
            className="button primary"
            disabled={busy || waitingForSelection || unavailableClaim}
          >
            {t("proofOffer.preview")}
          </Button>
        )}
        {preview && !unavailableClaim && failure !== "reload" && !needsReselection && failure !== "conflict" && (
          <Button unstyled type="button" className="button primary" disabled={busy} onClick={() => void offer()}>
            {t(
              uncertain
                ? "proofOffer.retry"
                : otherPending
                  ? "proofOffer.recovery.new"
                  : inline
                    ? "researchIssueCreate.save"
                    : "proofOffer.offer",
            )}
          </Button>
        )}
        {preview && !stale && !uncertain && !needsReselection && (
          <Button
            unstyled
            type="button"
            className="button"
            disabled={busy}
            onClick={() => {
              setPreview(undefined);
              setFailure(undefined);
            }}
          >
            {t("proofOffer.edit")}
          </Button>
        )}
        {!uncertain && (
          <Button unstyled type="button" className="button" disabled={busy} onClick={reset}>
            {t("common.cancel")}
          </Button>
        )}
      </div>
    </form>
  );
}
