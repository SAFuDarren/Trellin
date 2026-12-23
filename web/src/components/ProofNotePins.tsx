import { Button } from "../ui/Button";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";
import {
  proofNotePinId,
  readProofNotePin,
  type ProofNotePin,
  type ProofNotePinChange,
  type ProofNotePinRef,
  type ProofNotePinsSnapshot,
} from "../api/proofNotePins";
import { Picker } from "./FloatingControls";

type ChangePin = (change: ProofNotePinChange) => Promise<void>;
export type PinNoteControls = { snapshot: ProofNotePinsSnapshot; busy: boolean; change: ChangePin };

function missingVersion(error: unknown) {
  return error instanceof ApiError && (error.status === 409 || error.status === 404);
}

export function PinProofNote({
  pin,
  controls,
  onReload,
}: {
  pin: ProofNotePinRef;
  controls: PinNoteControls;
  onReload: () => void;
}) {
  const { t } = useTranslation();
  const [error, setError] = useState<"stale" | "saveFailed">();
  const pinned = controls.snapshot.pins.some((entry) => proofNotePinId(entry) === proofNotePinId(pin));

  async function save() {
    setError(undefined);
    try {
      await controls.change({ action: "pin", ...pin });
    } catch (error) {
      setError(missingVersion(error) ? "stale" : "saveFailed");
    }
  }

  return (
    <div className="stack">
      {pinned ? (
        <p className="inline-note" role="status">
          {t("proofNotePins.pinned")}
        </p>
      ) : error === "stale" ? (
        <Button
          unstyled
          type="button"
          className="button"
          onClick={() => {
            setError(undefined);
            onReload();
          }}
        >
          {t("proofOffer.reload")}
        </Button>
      ) : (
        <Button unstyled type="button" className="button" disabled={controls.busy} onClick={() => void save()}>
          {t("proofNotePins.pin")}
        </Button>
      )}
      {error && (
        <p className="inline-note" role="alert">
          {t(`proofNotePins.${error}`)}
        </p>
      )}
    </div>
  );
}

type ViewNode = (pin: ProofNotePinRef, signal: AbortSignal) => Promise<void>;

function PinnedNotePanel({
  session,
  pin,
  busy,
  change,
  onViewNode,
  onClose,
}: {
  session: string;
  pin: ProofNotePin;
  busy: boolean;
  change: ChangePin;
  onViewNode: ViewNode;
  onClose: (restoreFocus: boolean) => void;
}) {
  const { t } = useTranslation();
  const title = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const viewRequest = useRef<AbortController | null>(null);
  const [result, setResult] = useState<{ text?: string; error?: "stale" | "readFailed" }>();
  const [actionError, setActionError] = useState<"removeFailed" | "nodeUnavailable">();
  const [checkingNode, setCheckingNode] = useState(false);

  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
    return () => viewRequest.current?.abort();
  }, []);
  const { claim_id, node_id, revision } = pin;
  useEffect(() => {
    const controller = new AbortController();
    void readProofNotePin(session, { claim_id, node_id, revision }, controller.signal).then(
      (note) => {
        if (!controller.signal.aborted) setResult({ text: note.text });
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setResult({ error: missingVersion(error) ? "stale" : "readFailed" });
      },
    );
    return () => controller.abort();
  }, [session, claim_id, node_id, revision]);

  async function remove() {
    setActionError(undefined);
    try {
      await change({ action: "unpin", claim_id, node_id, revision });
      onClose(true);
    } catch {
      setActionError("removeFailed");
    }
  }

  async function view() {
    if (viewRequest.current) return;
    const controller = new AbortController();
    viewRequest.current = controller;
    setCheckingNode(true);
    setActionError(undefined);
    try {
      await onViewNode({ claim_id, node_id, revision }, controller.signal);
      if (!controller.signal.aborted) onClose(false);
    } catch {
      if (!controller.signal.aborted) setActionError("nodeUnavailable");
    } finally {
      viewRequest.current = null;
      if (!controller.signal.aborted) setCheckingNode(false);
    }
  }

  const error = pin.status === "stale" ? "stale" : result?.error;
  return (
    <dialog
      ref={dialog}
      className="project-entry"
      aria-labelledby={title}
      onClose={() => onClose(true)}
      onCancel={(event) => {
        event.preventDefault();
        onClose(true);
      }}
    >
      <header className="project-entry-head">
        <h2 id={title}>{t("proofNotePins.note")}</h2>
        <Button unstyled type="button" className="button" onClick={() => onClose(true)}>
          {t("proofNotePins.close")}
        </Button>
      </header>
      <div className="project-entry-body stack">
        <p>
          <strong>{pin.claim_title}</strong>
          {pin.node_title && <> · {pin.node_title}</>}
        </p>
        {error ? (
          <p className="inline-note" role="status">
            {t(`proofNotePins.${error}`)}
          </p>
        ) : result?.text !== undefined ? (
          <pre className="code-block">{result.text}</pre>
        ) : (
          <p className="inline-note" role="status">
            {t("common.loading")}
          </p>
        )}
        {actionError && <p role="alert">{t(`proofNotePins.${actionError}`)}</p>}
        <div className="project-entry-buttons">
          <Button unstyled type="button" className="button" disabled={checkingNode || busy} onClick={() => void view()}>
            {t("proofNotePins.viewNode")}
          </Button>
          <Button
            unstyled
            type="button"
            className="button"
            disabled={busy || checkingNode}
            onClick={() => void remove()}
          >
            {t("proofNotePins.remove")}
          </Button>
        </div>
      </div>
    </dialog>
  );
}

export function ProofNotePins({
  session,
  controls: { snapshot, busy, change },
  onViewNode,
}: {
  session: string;
  controls: PinNoteControls;
  onViewNode: ViewNode;
}) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<string>();
  const [visibilityError, setVisibilityError] = useState(false);
  const browse = useRef<HTMLButtonElement>(null);
  const visibility = useRef<HTMLButtonElement>(null);
  const pin = snapshot.visible ? snapshot.pins.find((entry) => proofNotePinId(entry) === selected) : undefined;
  useEffect(() => {
    if (selected && !pin) setSelected(undefined);
  }, [selected, pin]);

  function close(restoreFocus: boolean) {
    setSelected(undefined);
    if (restoreFocus) {
      window.requestAnimationFrame(() => (browse.current?.disabled ? visibility.current : browse.current)?.focus());
    }
  }

  async function toggle() {
    setVisibilityError(false);
    try {
      await change({ action: "visibility", visible: !snapshot.visible });
    } catch {
      setVisibilityError(true);
    }
  }

  return (
    <section className="workbench-map-status" aria-label={t("proofNotePins.layer")}>
      <span>{t("proofNotePins.layer")}</span>
      <Button unstyled type="button" className="button" ref={visibility} disabled={busy} onClick={() => void toggle()}>
        {t(snapshot.visible ? "proofNotePins.hide" : "proofNotePins.show")}
      </Button>
      {snapshot.visible && (
        <Picker
          label={t("proofNotePins.browse")}
          triggerRef={browse}
          disabled={!snapshot.pins.length || busy}
          searchLabel={t("proofNotePins.search")}
          emptyLabel={t("proofNotePins.empty")}
          triggerClassName="button"
          className="project-canvas-popover"
          focusOnSelect={false}
          groups={[
            {
              options: snapshot.pins.map((entry) => {
                const title = [entry.claim_title, entry.node_title].filter(Boolean).join(" · ");
                return {
                  id: proofNotePinId(entry),
                  label: t("proofNotePins.open", { title }),
                  detail: entry.status === "stale" ? t("proofNotePins.stale") : undefined,
                };
              }),
            },
          ]}
          onSelect={setSelected}
        />
      )}
      {visibilityError && <p role="alert">{t("proofNotePins.visibilityFailed")}</p>}
      {pin && (
        <PinnedNotePanel
          key={proofNotePinId(pin)}
          session={session}
          pin={pin}
          busy={busy}
          change={change}
          onViewNode={onViewNode}
          onClose={close}
        />
      )}
    </section>
  );
}
