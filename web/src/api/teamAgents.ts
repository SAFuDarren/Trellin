import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, api } from "./client";

export const AGENT_AVATARS = ["initials", "book", "compass", "spark"] as const;

export type TeamAgent = {
  id: string;
  revision: number;
  connection_id: string;
  name: string;
  description: string;
  avatar: (typeof AGENT_AVATARS)[number];
  instructions: string;
  starters: string[];
  skills?: string[];
};

const teamAgentsKey = (session: string) => ["team-agents", session];

export function useTeamAgents(session: string, enabled = true) {
  return useQuery({
    queryKey: teamAgentsKey(session),
    queryFn: ({ signal }) => api<{ agents: TeamAgent[] }>(session, "/api/team-agents", { signal }),
    enabled,
    retry: false,
  });
}

export type TeamAgentDraftPreview = {
  connection_id: string;
  recipient: string;
  external: boolean;
  requires_approval: boolean;
  payload_sha256: string;
  payload_preview: string;
};

export type TeamAgentSuggestedSkill = {
  id: string;
  name: string;
  availability: "installed" | "built_in" | "optional";
  description: string;
};

export type TeamAgentDraftResult = {
  name: string;
  description: string;
  avatar: (typeof AGENT_AVATARS)[number];
  instructions: string;
  starters: string[];
  suggested_skills: TeamAgentSuggestedSkill[];
  connection_id: string;
  external: boolean;
  payload_sha256: string;
};

export function usePreviewTeamAgentDraft(session: string) {
  return useMutation({
    mutationFn: (payload: { goal: string; constraints?: string; connection_id: string; locale?: "en" | "zh-CN" }) =>
      api<{ preview: TeamAgentDraftPreview }>(session, "/api/team-agents/draft-preview", { data: payload }),
  });
}

export function useGenerateTeamAgentDraft(session: string) {
  return useMutation({
    mutationFn: (payload: {
      goal: string;
      constraints?: string;
      connection_id: string;
      locale?: "en" | "zh-CN";
      payload_sha256: string;
      approved: boolean;
    }) => api<{ draft: TeamAgentDraftResult }>(session, "/api/team-agents/draft", { data: payload }),
  });
}

export function useSaveTeamAgent(session: string) {
  const queries = useQueryClient();
  const key = teamAgentsKey(session);
  return useMutation({
    mutationFn: (agent: TeamAgent) => api<{ agent: TeamAgent }>(session, "/api/team-agents/save", { data: agent }),
    onSuccess: async ({ agent }) => {
      await queries.cancelQueries({ queryKey: key });
      queries.setQueryData<{ agents: TeamAgent[] }>(key, (current) => ({
        agents: [...(current?.agents ?? []).filter((item) => item.id !== agent.id), agent],
      }));
      void queries.invalidateQueries({ queryKey: key });
      void queries.invalidateQueries({ queryKey: ["team-agent-history", session, agent.id] });
      void queries.invalidateQueries({ queryKey: ["team-skills", session] });
    },
    onError: (error) => {
      if (error instanceof ApiError && (error.code ?? error.message) === "team_agents.conflict") {
        void queries.invalidateQueries({ queryKey: key });
      }
    },
  });
}
