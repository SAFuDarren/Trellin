import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import { formatShortcut } from "../../shortcuts";
import { destinationHref } from "../../shell/spaces";
import {
  refreshRecordedQueries,
  type RecordedWorkbenchAction,
  type RefreshResult,
} from "../../shell/workspaceEventQueries";
import { normalizeReferenceCode } from "../../workbench/text";
import { Menu } from "../FloatingControls";
import { RefreshRetryAlert } from "./RefreshRetryAlert";
import { ReviewFields } from "./ReviewFields";
import { reviewIdentity, useReviewSigner } from "./review";

type DraftTheorem = { id: string; sha256: string; title: string; wording: string; lean: string; source: string };
type GoalDraft = { title: string; wording: string; lean: string; code: string };
type AddedTheorem =
  | { kind: "library"; status: "draft" | "confirmed"; id: string; sha256: string }
  | { kind: "goal"; status: "open"; claim_id: string };

export function TheoremPane({
  session,
  onRecorded,
  onClose,
}: {
  session: string;
  onRecorded: (action: RecordedWorkbenchAction, keepOpen?: boolean) => Promise<RefreshResult>;
  onClose?: () => void;
}) {
  const { t } = useTranslation();
  const signer = useReviewSigner(session);
  const queries = useQueryClient();
  const [kind, setKind] = useState<"goal" | "library">("goal");
  const [title, setTitle] = useState("");
  const [wording, setWording] = useState("");
  const [lean, setLean] = useState("");
  const [source, setSource] = useState("");
  const [code, setCode] = useState("");
  const [codeOpen, setCodeOpen] = useState(false);
  const [addAnother, setAddAnother] = useState(false);
  const [reviewGoal, setReviewGoal] = useState<GoalDraft | null>(null);
  const [active, setActive] = useState<DraftTheorem | null>(null);
  const [message, setMessage] = useState("");
  const [failedRefresh, setFailedRefresh] = useState<readonly (readonly string[])[]>([]);
  const [retryingRefresh, setRetryingRefresh] = useState(false);
  const refreshRun = useRef(0);
  const pending = useQuery({
    queryKey: ["manual-theorems", session],
    queryFn: ({ signal }) =>
      api<{ drafts: DraftTheorem[]; claim_codes?: boolean }>(session, "/api/theorems", { signal }),
    retry: false,
  });

  function resetComposer() {
    setTitle("");
    setWording("");
    setLean("");
    setSource("");
    setCode("");
    setReviewGoal(null);
    setActive(null);
  }

  async function trackRefresh(run: () => Promise<RefreshResult>) {
    const runId = ++refreshRun.current;
    setFailedRefresh([]);
    const { failed } = await run();
    if (refreshRun.current === runId) setFailedRefresh(failed);
  }

  async function retryRefresh() {
    if (!failedRefresh.length || retryingRefresh) return;
    const keys = failedRefresh;
    const runId = ++refreshRun.current;
    setRetryingRefresh(true);
    try {
      const { failed } = await refreshRecordedQueries(queries, keys);
      if (refreshRun.current === runId) setFailedRefresh(failed);
    } finally {
      if (refreshRun.current === runId) setRetryingRefresh(false);
    }
  }

  const add = useMutation({
    mutationFn: async (data: Record<string, unknown>) => {
      const result = await api<AddedTheorem>(session, "/api/theorems", { data });
      return { result, data };
    },
    onSuccess: ({ result, data }) => {
      if (result.kind === "goal") {
        if (addAnother) {
          setMessage(t("canvasShell.goalAdded"));
          resetComposer();
        }
        void onRecorded({ kind: "theorem-goal", claimId: result.claim_id }, addAnother);
      } else {
        setMessage(t(result.status === "confirmed" ? "projectEntry.theorem.confirmed" : "projectEntry.theorem.saved"));
        if (result.status === "draft") {
          setActive({
            title: String(data.title ?? ""),
            wording: String(data.wording ?? ""),
            lean: String(data.lean ?? ""),
            source: String(data.source ?? ""),
            id: result.id,
            sha256: result.sha256,
          });
        }
        void trackRefresh(() =>
          onRecorded({ kind: result.status === "confirmed" ? "theorem-confirm" : "theorem-draft" }),
        );
      }
    },
  });

  const confirm = useMutation({
    mutationFn: (data: FormData) =>
      api<AddedTheorem>(session, "/api/theorems/confirm", {
        data: { id: active!.id, sha256: active!.sha256, ...reviewIdentity(data) },
      }),
    onSuccess: () => {
      resetComposer();
      setMessage(t("projectEntry.theorem.confirmed"));
      void trackRefresh(() => onRecorded({ kind: "theorem-confirm" }));
    },
  });

  function submitCompose(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setMessage("");
    setFailedRefresh([]);
    const fields = {
      title: title.trim(),
      wording: wording.trim(),
      lean: lean.trim(),
      source: source.trim(),
    };
    const normalizedCode = normalizeReferenceCode(code);
    if (kind === "goal") {
      // Explicit second step before any goal write occurs (#167).
      setReviewGoal({ title: fields.title, wording: fields.wording, lean: fields.lean, code: normalizedCode });
      return;
    }
    add.mutate({ ...fields, kind: "library" });
  }

  function submitGoalReview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reviewGoal) return;
    setMessage("");
    setFailedRefresh([]);
    const form = new FormData(event.currentTarget);
    add.mutate({
      title: reviewGoal.title,
      wording: reviewGoal.wording,
      lean: reviewGoal.lean,
      source: "",
      kind: "goal",
      confirmed: form.has("confirmed"),
      ...reviewIdentity(form),
      ...(reviewGoal.code ? { code: reviewGoal.code } : {}),
    });
  }

  function confirmTheorem(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFailedRefresh([]);
    confirm.mutate(new FormData(event.currentTarget));
  }

  function handleShortcut(event: KeyboardEvent<HTMLFormElement>) {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && !event.nativeEvent.isComposing) {
      event.preventDefault();
      event.currentTarget.requestSubmit();
    }
  }

  const failure = active ? confirm.error : add.error;
  const pendingCount = pending.data?.drafts?.length ?? 0;
  const kindLabel = t(kind === "goal" ? "projectEntry.theorem.goal" : "projectEntry.theorem.library");
  const destinationLabel = t(
    kind === "goal" ? "projectEntry.theorem.destinationShortGoal" : "projectEntry.theorem.destinationShortLibrary",
  );
  const submitHint = formatShortcut("Meta+Enter");

  return (
    <>
      {message && (
        <p className="project-entry-status" role="status">
          {message}
        </p>
      )}
      {failure && (
        <p className="project-entry-status" role="alert">
          {t(`errors.${failure.message}`, { defaultValue: t("projectEntry.failed") })}
        </p>
      )}
      {failedRefresh.length > 0 && <RefreshRetryAlert retrying={retryingRefresh} onRetry={() => void retryRefresh()} />}

      {active ? (
        <form className="project-entry-form" onSubmit={confirmTheorem} onKeyDown={handleShortcut}>
          <h3>{active.title}</h3>
          <p>{active.wording}</p>
          <pre className="code-block">{active.lean}</pre>
          {active.source && <p className="project-entry-note">{active.source}</p>}
          <p className="project-entry-note">{t("projectEntry.theorem.libraryReview")}</p>
          <ReviewFields signer={signer} />
          <div className="project-entry-buttons">
            <button className="button" type="button" disabled={confirm.isPending} onClick={() => setActive(null)}>
              {t("projectEntry.theorem.back")}
            </button>
            <button className="button primary" type="submit" disabled={confirm.isPending}>
              {t(confirm.isPending ? "common.loading" : "projectEntry.theorem.confirm")}
              <kbd className="theorem-submit-hint" aria-hidden="true">
                {submitHint}
              </kbd>
            </button>
          </div>
        </form>
      ) : reviewGoal ? (
        <form className="project-entry-form" onSubmit={submitGoalReview} onKeyDown={handleShortcut}>
          <h3>{reviewGoal.title}</h3>
          {reviewGoal.code && <p className="project-entry-note">{reviewGoal.code}</p>}
          <p>{reviewGoal.wording}</p>
          <pre className="code-block">{reviewGoal.lean}</pre>
          <label className="project-entry-check">
            <input name="confirmed" type="checkbox" required />
            {t("projectEntry.theorem.goalReview")}
          </label>
          <ReviewFields signer={signer} />
          <div className="project-entry-buttons">
            <button className="button" type="button" disabled={add.isPending} onClick={() => setReviewGoal(null)}>
              {t("projectEntry.theorem.back")}
            </button>
            <button className="button primary" type="submit" disabled={add.isPending}>
              {t(add.isPending ? "common.loading" : "projectEntry.theorem.saveGoal")}
              <kbd className="theorem-submit-hint" aria-hidden="true">
                {submitHint}
              </kbd>
            </button>
          </div>
        </form>
      ) : (
        <form className="project-entry-form" onSubmit={submitCompose} onKeyDown={handleShortcut}>
          <label>
            {t("projectEntry.title")}
            <input
              name="title"
              maxLength={300}
              required
              value={title}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <label>
            {t("projectEntry.theorem.wording")}
            <textarea
              name="wording"
              rows={2}
              maxLength={4000}
              required
              value={wording}
              onChange={(event) => setWording(event.target.value)}
            />
          </label>
          <label>
            {t("projectEntry.lean")}
            <textarea
              className="project-entry-lean"
              name="lean"
              rows={3}
              maxLength={4000}
              required
              value={lean}
              onChange={(event) => setLean(event.target.value)}
            />
          </label>
          {kind === "library" && (
            <label>
              {t("projectEntry.theorem.source")}
              <input
                name="source"
                maxLength={1000}
                value={source}
                onChange={(event) => setSource(event.target.value)}
              />
            </label>
          )}
          {kind === "goal" && codeOpen && pending.data?.claim_codes && (
            <div>
              <label>
                {t("claimCodes.optional")}
                <input
                  name="code"
                  maxLength={12}
                  autoCapitalize="characters"
                  spellCheck={false}
                  value={code}
                  onChange={(event) => setCode(event.target.value)}
                  aria-describedby="optional-claim-code"
                />
              </label>
              <p id="optional-claim-code" className="project-entry-note">
                {t("claimCodes.auto")}
              </p>
            </div>
          )}
          <div className="theorem-composer-chips">
            <Menu
              label={t("projectEntry.theorem.kind")}
              trigger={kindLabel}
              triggerClassName="theorem-chip"
              placement="top-start"
              groups={[
                {
                  options: [
                    {
                      id: "goal",
                      label: t("projectEntry.theorem.goal"),
                      onSelect: () => setKind("goal"),
                    },
                    {
                      id: "library",
                      label: t("projectEntry.theorem.library"),
                      onSelect: () => setKind("library"),
                    },
                  ],
                },
              ]}
            />
            {kind === "goal" && pending.data?.claim_codes && (
              /* trellin-native: no shared Button primitive yet (#226); inline toggle chip for optional claim code */
              <button
                type="button"
                className="theorem-chip"
                aria-expanded={codeOpen}
                onClick={() => setCodeOpen((open) => !open)}
              >
                {code.trim()
                  ? t("projectEntry.theorem.codeChipValue", { code: code.trim() })
                  : t("projectEntry.theorem.codeChip")}
              </button>
            )}
            <span className="theorem-chip theorem-chip-static" title={t("projectEntry.theorem.separateProject")}>
              {destinationLabel}
            </span>
          </div>
          <div className="theorem-composer-foot">
            <label className="theorem-add-another">
              <input type="checkbox" checked={addAnother} onChange={(event) => setAddAnother(event.target.checked)} />
              {t("projectEntry.theorem.addAnother")}
            </label>
            {
              /* trellin-native: no shared Button primitive yet (#226); native form submit button with shortcut hint */
              <button className="button primary" type="submit" disabled={add.isPending}>
                {t(
                  add.isPending
                    ? "common.loading"
                    : kind === "goal"
                      ? "projectEntry.theorem.continueReview"
                      : "projectEntry.theorem.saveDraft",
                )}
                <kbd className="theorem-submit-hint" aria-hidden="true">
                  {submitHint}
                </kbd>
              </button>
            }
          </div>
        </form>
      )}
      {!active && !reviewGoal && pendingCount > 0 && (
        <div className="theorem-pending-link">
          <span>{t("projectEntry.theorem.pendingInReview", { count: pendingCount })}</span>
          <a href={destinationHref("review")} onClick={() => onClose?.()}>
            {t("projectEntry.theorem.openReview")}
          </a>
        </div>
      )}
    </>
  );
}
