// SPDX-License-Identifier: Apache-2.0
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

export type TeamSkillSourceType = "manual" | "folder" | "url";

export type TeamSkillAgentRef = {
  id: string;
  name: string;
};

export type TeamSkill = {
  id: string;
  slug: string;
  revision: number;
  name: string;
  description: string;
  body: string;
  source_type: TeamSkillSourceType;
  source_ref: string;
  sha256: string;
  created_at: string;
  updated_at: string;
  used_by_agents: TeamSkillAgentRef[];
};

export type TeamSkillPreview = {
  name: string;
  slug: string;
  description: string;
  body: string;
  source_type: TeamSkillSourceType;
  source_ref: string;
  sha256: string;
  warnings: string[];
};

export type TeamAgentInstructionVersion = {
  revision: number;
  instructions: string;
  saved_at: string;
};

export type TeamRuntimePresence = {
  id: string;
  name: string;
  provider: string;
  state: "online" | "offline" | "recently_lost";
  reason: string;
  last_seen_at: string | null;
  checked_at: string;
};

export type SaveSkillPayload = {
  id?: string;
  revision?: number;
  slug?: string;
  name: string;
  description: string;
  body: string;
  source_type: TeamSkillSourceType;
  source_ref: string;
};

export function useTeamSkills(session: string, enabled = true) {
  return useQuery({
    queryKey: ["team-skills", session],
    enabled,
    retry: false,
    queryFn: ({ signal }) =>
      api<{ workspace_id: string; skills: TeamSkill[] }>(session, "/api/team-skills", { signal }),
  });
}

export function useTeamSkillActions(session: string) {
  const client = useQueryClient();
  const invalidate = () => client.invalidateQueries({ queryKey: ["team-skills", session] });

  const preview = useMutation({
    mutationFn: (payload: { source_type: TeamSkillSourceType; source_ref?: string; raw_markdown?: string }) =>
      api<{ preview: TeamSkillPreview }>(session, "/api/team-skills/preview", { data: payload }),
  });

  const save = useMutation({
    mutationFn: (payload: SaveSkillPayload) =>
      api<{ skill: TeamSkill }>(session, "/api/team-skills/save", { data: payload }),
    onSuccess: invalidate,
  });

  const remove = useMutation({
    mutationFn: (payload: { id: string; revision?: number }) =>
      api<{ deleted: boolean; id: string }>(session, "/api/team-skills/delete", { data: payload }),
    onSuccess: invalidate,
  });

  return { preview, save, remove };
}

export function useTeamAgentHistory(session: string, agentId: string, enabled = true) {
  return useQuery({
    queryKey: ["team-agent-history", session, agentId],
    enabled: enabled && Boolean(agentId),
    retry: false,
    queryFn: ({ signal }) =>
      api<{ agent_id: string; versions: TeamAgentInstructionVersion[] }>(
        session,
        `/api/team-agents/history?agent=${encodeURIComponent(agentId)}`,
        { signal },
      ),
  });
}

export function useTeamRuntimePresence(session: string, enabled = true) {
  return useQuery({
    queryKey: ["team-runtime-presence", session],
    enabled,
    retry: false,
    queryFn: ({ signal }) =>
      api<{ workspace_id: string; runtimes: TeamRuntimePresence[] }>(session, "/api/team-runtimes/presence", {
        signal,
      }),
  });
}
