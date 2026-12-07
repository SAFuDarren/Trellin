import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import { modelConnectionsKey, type ModelConnection } from "./modelConnections";

export const EXECUTE_AND_REVIEW = "execute-and-review";
export const SQUAD_ROLES = ["executor", "reviewer"] as const;
export type SquadRole = (typeof SQUAD_ROLES)[number];
export const ADVANCEMENT_POLICIES = ["human_gate", "ready_to_approve"] as const;
export type AdvancementPolicy = (typeof ADVANCEMENT_POLICIES)[number];
export const PROMOTION_POLICIES = ["report_only", "promote_to_library", "apply_to_folder"] as const;
export type PromotionPolicy = (typeof PROMOTION_POLICIES)[number];
export type RoleGuidance = Partial<Record<"proposer" | "executor" | "reviewer", string>>;

export type Squad = {
  id: string;
  revision: number;
  name: string;
  template_id: string;
  template_version: number;
  executor_id: string;
  reviewer_id: string;
  proposer_id?: string;
  methodology_preset_id?: string;
  role_guidance?: RoleGuidance;
  advancement_policy?: AdvancementPolicy;
  promotion_policy?: PromotionPolicy;
};

export type MethodologyPreset = {
  id: string;
  revision: number;
  builtin: boolean;
  name: string;
  summary: string;
  proposer_rules: string;
  executor_rules: string;
  reviewer_rules: string;
};

export type MethodologyPresetDraft = Omit<MethodologyPreset, "builtin">;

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

type SquadSnapshot = { templates: SquadTemplate[]; squads: Squad[]; presets?: MethodologyPreset[] };
export type SquadConnection = Pick<ModelConnection, "id" | "status" | "fingerprint">;

export type ResearchIssueProposal = {
  title: string;
  question: string;
  deliverable: string;
  acceptance_criteria: string;
  rationale: string;
  proposer_name: string;
  squad_name: string;
  methodology_preset_id?: string | null;
};

const teamSquadsKey = (session: string) => ["team-squads", session];

export function useTeamSquads(session: string, enabled = true) {
  return useQuery({
    queryKey: teamSquadsKey(session),
    queryFn: ({ signal }) => api<SquadSnapshot>(session, "/api/team-squads", { signal }),
    enabled,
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

export function useSaveMethodologyPreset(session: string) {
  const queries = useQueryClient();
  const key = teamSquadsKey(session);
  return useMutation({
    mutationFn: (preset: MethodologyPresetDraft) =>
      api<{ preset: MethodologyPreset }>(session, "/api/team-squads/presets/save", { data: preset }),
    onSuccess: async ({ preset }) => {
      await queries.cancelQueries({ queryKey: key });
      queries.setQueryData<SquadSnapshot>(key, (current) => {
        if (!current) return current;
        const existing = current.presets ?? [];
        return { ...current, presets: [...existing.filter((item) => item.id !== preset.id), preset] };
      });
      void queries.invalidateQueries({ queryKey: key });
    },
  });
}

export function useDeleteMethodologyPreset(session: string) {
  const queries = useQueryClient();
  const key = teamSquadsKey(session);
  return useMutation({
    mutationFn: (id: string) => api<{ deleted: string }>(session, "/api/team-squads/presets/delete", { data: { id } }),
    onSuccess: async ({ deleted }) => {
      await queries.cancelQueries({ queryKey: key });
      queries.setQueryData<SquadSnapshot>(key, (current) => {
        if (!current) return current;
        return {
          ...current,
          presets: (current.presets ?? []).filter((item) => item.id !== deleted),
          squads: current.squads.map((squad) => {
            if (squad.methodology_preset_id !== deleted) return squad;
            const copy = { ...squad };
            delete copy.methodology_preset_id;
            return copy;
          }),
        };
      });
      void queries.invalidateQueries({ queryKey: key });
    },
  });
}

export async function proposeResearchIssue(
  session: string,
  request: { squad_id: string; prompt: string; claim_id?: string },
) {
  const { proposal } = await api<{ proposal: ResearchIssueProposal }>(session, "/api/team-squads/propose", {
    data: request,
  });
  return proposal;
}
