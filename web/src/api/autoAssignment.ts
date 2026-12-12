import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "./client";
import { useFallbackInterval } from "./liveUpdates";
import { type SquadRunPreview } from "./squadRuns";

const ROOT = "/api/squad-runs/auto-claim";

export type AutoAuthorization = {
  id: string;
  offer_id: string;
  state: "pending" | "claimed" | "revoked";
  run_id: string | null;
  executor_id?: string | null;
  reason?: string | null;
};

export type DispatchRequest = { run_id: string; offer_id: string; squad_ids: string[] };
export type DispatchPreview = DispatchRequest & {
  token: string | null;
  max_calls: number;
  max_rework: number;
  candidates: {
    squad_id: string;
    executor_id: string;
    reviewer_id: string;
    scopes: SquadRunPreview["scopes"];
    outgoing: SquadRunPreview["outgoing"];
  }[];
  excluded: { squad_id: string; reason: string }[];
};

type AuthorizationList = { authorizations: AutoAuthorization[]; available: boolean };
export const autoAssignmentKey = (session: string) => ["work-auto-assignment", session];
export const autoAssignmentDetailKey = (session: string, offer: string) => [...autoAssignmentKey(session), offer];

async function readAuthorizations(session: string, offer?: string, signal?: AbortSignal): Promise<AuthorizationList> {
  try {
    const path = offer ? ROOT + "?offer=" + encodeURIComponent(offer) : ROOT;
    const { authorizations } = await api<{ authorizations: AutoAuthorization[] }>(session, path, { signal });
    if (!Array.isArray(authorizations) || (offer && authorizations.some((row) => row.offer_id !== offer))) {
      throw new ApiError(409, "squadRun.mismatched_record");
    }
    return { authorizations, available: true };
  } catch (error) {
    if (error instanceof ApiError && (error.status === 404 || (error.code ?? error.message) === "agentWork.upgrade")) {
      return { authorizations: [], available: false };
    }
    throw error;
  }
}

export function useAutoAssignment(session: string, offer?: string, enabled = true) {
  const fallback = useFallbackInterval(8000);
  return useQuery({
    queryKey: offer ? autoAssignmentDetailKey(session, offer) : [...autoAssignmentKey(session), "board"],
    queryFn: ({ signal }) => readAuthorizations(session, offer, signal),
    enabled,
    refetchInterval: ({ state }) =>
      state.data?.available && state.data.authorizations.some((row) => row.state === "pending") ? 5000 : fallback,
    retry: false,
  });
}

export async function previewAutoAssignment(session: string, data: DispatchRequest) {
  const preview = await api<DispatchPreview>(session, ROOT + "/preview", { data });
  if (
    preview.run_id !== data.run_id ||
    preview.offer_id !== data.offer_id ||
    Boolean(preview.token) !== preview.candidates.length > 0 ||
    preview.candidates.some(
      ({ squad_id, executor_id, reviewer_id, scopes }) =>
        !data.squad_ids.includes(squad_id) ||
        scopes.executor.agent_id !== executor_id ||
        scopes.reviewer.agent_id !== reviewer_id ||
        scopes.executor.external !== false ||
        scopes.reviewer.external !== false,
    )
  )
    throw new ApiError(409, "squadRun.mismatched_record");
  return preview;
}

function verifyAuthorization(authorization: AutoAuthorization, run: string, offer: string) {
  if (
    authorization.id !== run ||
    authorization.offer_id !== offer ||
    (authorization.state === "claimed" && authorization.run_id !== run)
  ) {
    throw new ApiError(409, "squadRun.mismatched_record");
  }
  return authorization;
}

export async function authorizeAutoAssignment(session: string, request: DispatchRequest, token: string) {
  let result;
  try {
    result = await api<{ authorization: AutoAuthorization }>(session, ROOT + "/authorize", {
      data: { ...request, token, confirm_external: false },
    });
  } catch (error) {
    if (error instanceof ApiError && error.status < 500 && error.message !== "unreadable_response") throw error;
    const recorded = await readAuthorizations(session, request.offer_id).catch(() => undefined);
    const exact = recorded?.authorizations.find(({ id }) => id === request.run_id);
    if (!exact) throw new ApiError(503, "squadRun.approval_unknown");
    result = { authorization: exact };
  }
  return verifyAuthorization(result.authorization, request.run_id, request.offer_id);
}

export async function revokeAutoAssignment(session: string, run: string, offer: string) {
  const result = await api<{ authorization: AutoAuthorization }>(session, ROOT + "/revoke", {
    data: { run_id: run },
  });
  return verifyAuthorization(result.authorization, run, offer);
}
