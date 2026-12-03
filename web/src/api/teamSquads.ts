import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import { modelConnectionsKey, type ModelConnection } from "./modelConnections";

export const EXECUTE_AND_REVIEW = "execute-and-review";
export const SQUAD_ROLES = ["executor", "reviewer"] as const;
export type SquadRole = (typeof SQUAD_ROLES)[number];

export type Squad = {
  id: string;
  revision: number;
  name: string;
  template_id: string;
  template_version: number;
  executor_id: string;
  reviewer_id: string;
};

export type SquadTemplate = {
  id: string;
  version: number;
  max_rework: number;
  stages: {
    id: "execute" | "review" | "rework" | "review-rework" | "report";
    role?: SquadRole;
    after: string;
  }[];
};

type SquadSnapshot = { templates: SquadTemplate[]; squads: Squad[] };
export type SquadConnection = Pick<ModelConnection, "id" | "status" | "fingerprint">;

const teamSquadsKey = (session: string) => ["team-squads", session];

export function useTeamSquads(session: string) {
  return useQuery({
    queryKey: teamSquadsKey(session),
    queryFn: ({ signal }) => api<SquadSnapshot>(session, "/api/team-squads", { signal }),
    retry: false,
  });
}

export function useSquadConnections(session: string) {
  return useQuery({
    queryKey: [...modelConnectionsKey(session), "squad"],
    queryFn: ({ signal }) =>
      api<{ connections: SquadConnection[] }>(session, "/api/model-connections?scope=squad", { signal }),
    retry: false,
  });
}

export function useSaveSquad(session: string) {
  const queries = useQueryClient();
  const key = teamSquadsKey(session);
  return useMutation({
    mutationFn: (squad: Squad) => api<{ squad: Squad }>(session, "/api/team-squads/save", { data: squad }),
    onSuccess: async ({ squad }) => {
      await queries.cancelQueries({ queryKey: key });
      queries.setQueryData<SquadSnapshot>(key, (current) => {
        if (!current || current.squads.some((item) => item.id === squad.id && item.revision > squad.revision))
          return current;
        return { ...current, squads: [...current.squads.filter((item) => item.id !== squad.id), squad] };
      });
      void queries.invalidateQueries({ queryKey: key });
    },
  });
}
