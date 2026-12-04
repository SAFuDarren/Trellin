import { useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "./client";
import { workspaceId } from "./workspaceEvents";

export type ProofNotePinRef = { claim_id: string; node_id: string; revision: string };
export type ProofNotePin = ProofNotePinRef & {
  claim_title: string;
  node_title: string | null;
  status: "current" | "stale";
};
export type ProofNotePinsSnapshot = { available: boolean; visible: boolean; pins: ProofNotePin[] };
type PinnedProofNote = Omit<ProofNotePin, "status"> & { text: string };
export type ProofNotePinChange =
  | ({ action: "pin" | "unpin" } & ProofNotePinRef)
  | { action: "visibility"; visible: boolean };

const PATH = "/api/proof-note-pins";
export const proofNotePinsKey = (session: string, workspace: string | undefined) => [
  "proof-note-pins",
  session,
  workspace,
];
export const proofNotePinId = ({ claim_id, node_id, revision }: ProofNotePinRef) =>
  JSON.stringify([claim_id, node_id, revision]);

export async function readProofNotePin(session: string, pin: ProofNotePinRef, signal: AbortSignal) {
  const { claim_id, node_id, revision } = pin;
  const { note } = await api<{ note: PinnedProofNote }>(
    session,
    PATH + "/note?" + new URLSearchParams({ claim_id, node_id, revision }),
    { signal },
  );
  if (!note || proofNotePinId(note) !== proofNotePinId(pin) || typeof note.text !== "string") {
    throw new ApiError(409, "proof_note_pin.stale");
  }
  return note;
}

export function useProofNotePins(session: string, workspace: string | undefined) {
  const queries = useQueryClient();
  const key = proofNotePinsKey(session, workspace);
  const pending = useRef(false);
  const snapshot = useQuery({
    queryKey: key,
    enabled: workspaceId(workspace),
    queryFn: ({ signal }) => api<ProofNotePinsSnapshot>(session, PATH, { signal }),
    retry: false,
  });
  const save = useMutation({
    mutationFn: ({ session, change }: { session: string; workspace: string; change: ProofNotePinChange }) =>
      api<ProofNotePinsSnapshot>(session, PATH, { data: change }),
    onMutate: ({ session, workspace }) => queries.cancelQueries({ queryKey: proofNotePinsKey(session, workspace) }),
    onSuccess: (result, { session, workspace }) => queries.setQueryData(proofNotePinsKey(session, workspace), result),
  });
  return {
    snapshot: snapshot.data?.available === true ? snapshot.data : undefined,
    busy: save.isPending,
    change: async (change: ProofNotePinChange) => {
      if (!workspaceId(workspace) || pending.current) throw new Error("proof_note_pin.unavailable");
      pending.current = true;
      try {
        await save.mutateAsync({ session, workspace, change });
      } finally {
        pending.current = false;
      }
    },
  };
}
