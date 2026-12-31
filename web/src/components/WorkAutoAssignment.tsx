import { Button } from "../ui/Button";
import { useId, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";
import {
  autoAssignmentDetailKey,
  autoAssignmentKey,
  authorizeAutoAssignment,
  previewAutoAssignment,
  revokeAutoAssignment,
  type AutoAuthorization,
  type DispatchPreview,
  type DispatchRequest,
} from "../api/autoAssignment";
import { squadRunsKey, type ResearchOffer } from "../api/squadRuns";
import { SQUAD_ROLES, useTeamSquads } from "../api/teamSquads";
import { squadRunHref } from "../shell/route";
import { destinationHref } from "../shell/spaces";
import { squadRunError } from "./SquadRunApproval";

const LIMIT = 12;

export function WorkAutoAssignment({
  session,
  offer,
  latest,
}: {
  session: string;
  offer: ResearchOffer;
  latest?: AutoAuthorization;
}) {
  const { t } = useTranslation();
  const heading = useId();
  const queries = useQueryClient();
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [review, setReview] = useState<{ request: DispatchRequest; preview: DispatchPreview }>();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<{ message: string; uncertain: boolean }>();
  const inFlight = useRef(false);
  const waiting = latest?.state === "pending";
  const squads = useTeamSquads(session, open && !waiting);
  const options = squads.data?.squads ?? [];
  const names = new Map(options.map(({ id, name }) => [id, name]));

  function record(authorization: AutoAuthorization) {
    queries.setQueryData<{ authorizations: AutoAuthorization[]; available: boolean }>(
      autoAssignmentDetailKey(session, offer.id),
      (previous) => ({
        available: true,
        authorizations: [
          authorization,
          ...(previous?.authorizations ?? []).filter(({ id }) => id !== authorization.id),
        ],
      }),
    );
    void queries.invalidateQueries({ queryKey: autoAssignmentKey(session) });
    void queries.invalidateQueries({ queryKey: squadRunsKey(session) });
    setReview(undefined);
    setOpen(false);
  }

  async function act(action: "preview" | "authorize" | "revoke") {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setFailure(undefined);
    try {
      if (action === "preview") {
        const request = { run_id: crypto.randomUUID(), offer_id: offer.id, squad_ids: selected };
        setReview(undefined);
        const preview = await previewAutoAssignment(session, request);
        setReview({ request, preview });
      } else if (action === "authorize" && review?.preview.token) {
        record(await authorizeAutoAssignment(session, review.request, review.preview.token));
      } else if (action === "revoke" && latest) {
        record(await revokeAutoAssignment(session, latest.id, offer.id));
      }
    } catch (error) {
      const uncertain = error instanceof ApiError && error.message === "squadRun.approval_unknown";
      const fallback = action === "preview" ? "preview_failed" : "approve_failed";
      setFailure({
        message: uncertain ? t("autoAssignment.receiptUnknown") : squadRunError(t, error, fallback),
        uncertain,
      });
      if (action === "authorize" && !uncertain) setReview(undefined);
      if (action === "revoke") void queries.invalidateQueries({ queryKey: autoAssignmentKey(session) });
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  if (waiting) {
    return (
      <section className="agent-work-section squad-stack" aria-labelledby={heading}>
        <h3 id={heading}>{t("autoAssignment.title")}</h3>
        <p role="status">{t("autoAssignment.waiting")}</p>
        <p>{latest.reason ? t("autoAssignment.noCurrentCandidate") : t("autoAssignment.queued")}</p>
        {failure && <p role="alert">{failure.message}</p>}
        <div className="project-entry-buttons">
          <Button unstyled type="button" className="button" disabled={busy} onClick={() => void act("revoke")}>
            {t("autoAssignment.revoke")}
          </Button>
        </div>
      </section>
    );
  }

  if (latest?.state === "claimed") {
    return (
      <section className="agent-work-section squad-stack" aria-labelledby={heading}>
        <h3 id={heading}>{t("autoAssignment.title")}</h3>
        {latest.run_id && (
          <div className="project-entry-buttons">
            <a className="button" href={squadRunHref(latest.run_id)}>
              {t("autoAssignment.viewRun")}
            </a>
          </div>
        )}
      </section>
    );
  }

  return (
    <section className="agent-work-section squad-stack" aria-labelledby={heading}>
      <h3 id={heading}>{t("autoAssignment.title")}</h3>
      {latest?.state === "revoked" && (
        <p role="status">
          {t(latest.reason === "manual_run_present" ? "autoAssignment.manual" : "autoAssignment.revoked")}
        </p>
      )}
      {!open ? (
        <div className="project-entry-buttons">
          <Button
            unstyled
            type="button"
            className="button"
            onClick={() => setOpen(true)}
            disabled={offer.input_status !== "ready"}
          >
            {t("autoAssignment.choose")}
          </Button>
        </div>
      ) : (
        <>
          {squads.isPending ? (
            <p role="status">{t("common.loading")}</p>
          ) : squads.isError ? (
            <div className="project-entry-buttons">
              <p role="alert">{t("teamSquads.listFailed")}</p>
              <Button unstyled type="button" className="button" onClick={() => void squads.refetch()}>
                {t("teamAgents.retry")}
              </Button>
            </div>
          ) : options.length ? (
            <>
              <fieldset className="auto-assignment-choices" disabled={busy || failure?.uncertain}>
                <legend>{t("autoAssignment.candidates")}</legend>
                {options.map(({ id, name }) => (
                  <label key={id}>
                    <input
                      type="checkbox"
                      checked={selected.includes(id)}
                      disabled={!selected.includes(id) && selected.length >= LIMIT}
                      onChange={({ target }) => {
                        setSelected(target.checked ? [...selected, id] : selected.filter((item) => item !== id));
                        setReview(undefined);
                        setFailure(undefined);
                      }}
                    />
                    {name}
                  </label>
                ))}
              </fieldset>
              <div className="project-entry-buttons">
                <Button
                  unstyled
                  type="button"
                  className="button"
                  disabled={busy || failure?.uncertain || !selected.length}
                  onClick={() => void act("preview")}
                >
                  {t("autoAssignment.preview")}
                </Button>
                <Button
                  unstyled
                  type="button"
                  className="button"
                  disabled={busy || failure?.uncertain}
                  onClick={() => {
                    setOpen(false);
                    setReview(undefined);
                    setFailure(undefined);
                  }}
                >
                  {t("common.cancel")}
                </Button>
              </div>
            </>
          ) : (
            <p>
              {t("teamSquads.empty")} <a href={destinationHref("team", "squads")}>{t("squadRun.configure")}</a>
            </p>
          )}
          {review && (
            <div className="squad-preview squad-stack">
              {review.preview.candidates.length > 0 && (
                <>
                  <h4>{t("autoAssignment.reviewTitle")}</h4>
                  <p>{t("autoAssignment.localScope")}</p>
                  <p>
                    {t("squadRun.runLimits", { calls: review.preview.max_calls, rework: review.preview.max_rework })}
                  </p>
                  <p>{t("squadRun.handoffScope")}</p>
                  {review.preview.candidates.map(({ squad_id: id, scopes, outgoing }) => (
                    <div className="squad-stack" key={id}>
                      <strong>{names.get(id)}</strong>
                      <dl className="squad-facts">
                        {SQUAD_ROLES.map((role) => (
                          <div className="auto-assignment-role" key={role}>
                            <dt>{t(`teamSquads.roles.${role}`)}</dt>
                            <dd>
                              {scopes[role].agent_name}
                              <span className="meta">{scopes[role].connection.model}</span>
                            </dd>
                          </div>
                        ))}
                      </dl>
                      <details>
                        <summary>{t("squadRun.roleScope")}</summary>
                        {outgoing.input_pins.length > 0 && (
                          <p>{t("squadRun.inputCount", { count: outgoing.input_pins.length })}</p>
                        )}
                        {outgoing.source_snapshot && (
                          <p>
                            {t("squadRun.snapshotSize", {
                              files: outgoing.source_snapshot.file_count,
                              bytes: outgoing.source_snapshot.byte_count,
                            })}
                          </p>
                        )}
                        {SQUAD_ROLES.map((role) => (
                          <section key={role}>
                            <strong>{t(`teamSquads.roles.${role}`)}</strong>
                            <dl className="squad-facts">
                              {scopes[role].tools.length > 0 && (
                                <>
                                  <dt>{t("squadRun.tools")}</dt>
                                  <dd>{scopes[role].tools.join(", ")}</dd>
                                </>
                              )}
                              <dt>{t("teamAgents.instructions")}</dt>
                              <dd>{outgoing.role_instructions[role] || t("teamAgents.instructionsEmpty")}</dd>
                            </dl>
                            <p>
                              {t("squadRun.callLimits", {
                                seconds: scopes[role].limits.wall_seconds,
                                tokens: scopes[role].limits.max_output_tokens,
                              })}
                            </p>
                          </section>
                        ))}
                      </details>
                    </div>
                  ))}
                </>
              )}
              {review.preview.excluded.length > 0 && (
                <ul className="agent-work-list">
                  {review.preview.excluded.map(({ squad_id: id, reason }) => (
                    <li key={id}>
                      {names.get(id)} ·{" "}
                      {t(`autoAssignment.exclusion.${reason.split(".").at(-1)}`, {
                        defaultValue: squadRunError(t, reason, "capabilityUnavailable"),
                      })}
                    </li>
                  ))}
                </ul>
              )}
              {review.preview.token ? (
                <div className="project-entry-buttons">
                  <Button
                    unstyled
                    type="button"
                    className="button primary"
                    disabled={busy}
                    onClick={() => void act("authorize")}
                  >
                    {t(failure?.uncertain ? "squadRun.retryApproval" : "autoAssignment.authorize")}
                  </Button>
                </div>
              ) : (
                <p role="status">{t("autoAssignment.none")}</p>
              )}
            </div>
          )}
          {failure && <p role="alert">{failure.message}</p>}
        </>
      )}
    </section>
  );
}
