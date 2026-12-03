import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { api, ApiError } from "../api/client";
import { workspaceId as isUuid } from "../api/workspaceEvents";

type ProofNote = { claim_id: string; node_id: string; draft_revision: string };
type Direction = {
  title: string;
  deliverable: string;
  acceptance_criteria: string;
  required_capabilities: string[];
  proof_note: ProofNote;
};
type Preview = { direction: Direction; question: string; offerId: string };

type PendingOffer = { id: string; expires: number };
const PENDING_CHANGED = "trellin-pending-offers-changed";
const RETENTION_MS = 24 * 60 * 60 * 1000;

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

const endpointFor = (workspace: string) => `/api/v1/workspaces/${encodeURIComponent(workspace)}/research-issues`;

function OfferReceipt({ id }: { id: string }) {
  const { t } = useTranslation();
  return (
    <p role="status">
      <a
        href={`#agent-work/research-issues/offer/${encodeURIComponent(id)}`}
        aria-label={t("proofOffer.openWork", { id })}
      >
        {t("proofOffer.saved", { id })}
      </a>
    </p>
  );
}

export function OfferRecovery({ session, workspace }: { session: string; workspace: string }) {
  const { t } = useTranslation();
  const [rows, setRows] = useState(() => pendingOffers(workspace));
  const [found, setFound] = useState<string[]>([]);
  const [outcome, setOutcome] = useState<"missing" | "unavailable">();
  const [busy, setBusy] = useState(false);
  const checking = useRef(false);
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
    checking.current = true;
    setBusy(true);
    setOutcome(undefined);
    try {
      const { items } = await api<{ items: { id: string }[] }>(session, endpointFor(workspace));
      const visible = new Set(items.map((item) => item.id));
      const matches = expected.map((row) => row.id).filter((id) => visible.has(id));
      if (matches.length) setFound((previous) => [...new Set([...previous, ...matches])]);
      if (matches.length < expected.length) setOutcome("missing");
    } catch {
      setOutcome("unavailable");
    } finally {
      checking.current = false;
      setBusy(false);
    }
  }

  // Only consume receipts seen by this mounted, authorized reader. A late read
  // from a closed project cannot erase a pending receipt in another view.
  useEffect(() => {
    if (found.length) forgetPending(workspace, found);
  }, [found, workspace]);

  if (!rows.length && !found.length) return null;
  return (
    <section className="workbench-map-status" aria-label={t("proofOffer.recovery.title")}>
      {rows.length > 0 && (
        <button type="button" className="button" disabled={busy} onClick={() => void check()}>
          {t("proofOffer.recovery.check")}
        </button>
      )}
      {found.map((id) => (
        <OfferReceipt key={id} id={id} />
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
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [receipt, setReceipt] = useState<string>();
  const [failure, setFailure] = useState<string>();
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const ambiguous = useRef(false);
  const endpoint = endpointFor(workspace);
  useEffect(() => {
    if (receipt) forgetPending(workspace, [receipt]);
  }, [receipt, workspace]);

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || preview || receipt || failure === "reload") return;
    const fields = new FormData(event.currentTarget);
    const field = (name: string) => String(fields.get(name) ?? "").trim();
    const direction: Direction = {
      title: field("title"),
      deliverable: field("deliverable"),
      acceptance_criteria: field("acceptance"),
      required_capabilities: field("capabilities")
        .split(/[,\s]+/u)
        .filter(Boolean)
        .sort(),
      proof_note: note,
    };
    pending.current = true;
    setBusy(true);
    setFailure(undefined);
    try {
      const { draft } = await api<{ draft: Direction & { question: string } }>(session, endpoint + "/preview", {
        data: direction,
      });
      if (
        draft.proof_note?.claim_id !== note.claim_id ||
        draft.proof_note.node_id !== note.node_id ||
        draft.proof_note.draft_revision !== note.draft_revision
      ) {
        setFailure("reload");
        return;
      }
      ambiguous.current = false;
      setPreview({ direction, question: draft.question, offerId: crypto.randomUUID() });
    } catch (error) {
      setFailure(errorLabel(error));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function offer() {
    if (pending.current || !preview || receipt) return;
    pending.current = true;
    setBusy(true);
    setFailure(undefined);
    try {
      rememberPending(workspace, preview.offerId);
      const { issue } = await api<{ issue: { id: string } }>(session, endpoint, {
        data: { direction: preview.direction },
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
    setOpen(false);
  }

  const uncertain = Boolean(preview && failure === "failed");
  const otherPending = preview && pendingOffers(workspace).some((row) => row.id !== preview.offerId);

  if (!open) {
    return (
      <button type="button" className="button" onClick={() => setOpen(true)}>
        {t("proofOffer.open")}
      </button>
    );
  }

  if (receipt) {
    return (
      <div className="stack">
        <OfferReceipt id={receipt} />
        <button
          type="button"
          className="button"
          onClick={() => {
            setReceipt(undefined);
            setPreview(undefined);
            setFailure(undefined);
          }}
        >
          {t("proofOffer.another")}
        </button>
      </div>
    );
  }

  const stale = failure === "reload";
  return (
    <form className="decision" aria-label={t("proofOffer.open")} onSubmit={(event) => void prepare(event)}>
      <fieldset disabled={busy || Boolean(preview)} className="stack">
        <legend>{t("proofOffer.direction")}</legend>
        <label>
          {t("proofOffer.title")}
          <input name="title" required maxLength={160} />
        </label>
        <label>
          {t("proofOffer.deliverable")}
          <textarea name="deliverable" required maxLength={2000} rows={2} />
        </label>
        <label>
          {t("proofOffer.acceptance")}
          <textarea name="acceptance" required maxLength={4000} rows={2} />
        </label>
        <label>
          {t("proofOffer.capabilities")}
          <input name="capabilities" required maxLength={1055} />
        </label>
        <span className="inline-note">{t("proofOffer.capabilityHint")}</span>
      </fieldset>
      {preview && (
        <section className="stack" aria-label={t("proofOffer.preview")}>
          <h3>{t("proofOffer.question")}</h3>
          <p className="inline-note">{preview.question}</p>
          <p className="inline-note">{t("proofOffer.effect")}</p>
          {otherPending && <p className="inline-note">{t("proofOffer.recovery.separate")}</p>}
        </section>
      )}
      {failure && <p role="alert">{t(`proofOffer.errors.${failure}`)}</p>}
      <div className="row">
        {stale && (
          <button type="button" className="button" onClick={onReload}>
            {t("proofOffer.reload")}
          </button>
        )}
        {!preview && !stale && (
          <button type="submit" className="button primary" disabled={busy}>
            {t("proofOffer.preview")}
          </button>
        )}
        {preview && !stale && failure !== "conflict" && (
          <button type="button" className="button primary" disabled={busy} onClick={() => void offer()}>
            {t(uncertain ? "proofOffer.retry" : otherPending ? "proofOffer.recovery.new" : "proofOffer.offer")}
          </button>
        )}
        {preview && !stale && !uncertain && (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => {
              setPreview(undefined);
              setFailure(undefined);
            }}
          >
            {t("proofOffer.edit")}
          </button>
        )}
        {!uncertain && (
          <button type="button" className="button" disabled={busy} onClick={reset}>
            {t("common.cancel")}
          </button>
        )}
      </div>
    </form>
  );
}
