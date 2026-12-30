// SPDX-License-Identifier: Apache-2.0
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

export type PreferenceScope = "project" | "global";
export type PreferenceKind = "explicit" | "inferred";
export type PreferenceCategory = "questioning" | "evidence" | "workflow" | "communication" | "general";

export const PREFERENCE_CATEGORIES: readonly PreferenceCategory[] = [
  "questioning",
  "evidence",
  "workflow",
  "communication",
  "general",
];

export type AppliedPreference = {
  id: string;
  title: string;
  instruction: string;
  kind: PreferenceKind;
  scope: PreferenceScope;
  category: PreferenceCategory;
  source_type: "manual" | "conversation";
  source_thread_id: string | null;
  source_thread_title: string | null;
  source_excerpt: string | null;
  updated_at: string;
};

export type WorkingPreference = AppliedPreference & {
  revision: number;
  workspace_id: string | null;
  enabled: boolean;
  created_at: string;
};

export type WorkingPreferencesSnapshot = {
  workspace_id: string;
  learning_enabled: boolean;
  preferences: WorkingPreference[];
};

export type SavePreferencePayload = {
  id?: string;
  revision?: number;
  scope: PreferenceScope;
  kind?: PreferenceKind;
  category?: PreferenceCategory;
  title: string;
  instruction: string;
  enabled?: boolean;
  promote?: boolean;
};

const ROOT = "/api/working-preferences";
export const workingPreferencesKey = (session: string) => ["working-preferences", session];

export function useWorkingPreferences(session: string, enabled = true) {
  return useQuery({
    queryKey: workingPreferencesKey(session),
    enabled,
    retry: false,
    queryFn: ({ signal }) => api<WorkingPreferencesSnapshot>(session, ROOT, { signal }),
  });
}

export function useWorkingPreferenceActions(session: string) {
  const queries = useQueryClient();
  const refresh = () => queries.invalidateQueries({ queryKey: workingPreferencesKey(session) });

  const save = useMutation({
    mutationFn: (payload: SavePreferencePayload) =>
      api<{ preference: WorkingPreference }>(session, `${ROOT}/save`, { data: payload }),
    onSuccess: () => void refresh(),
  });

  const toggle = useMutation({
    mutationFn: (payload: { id: string; enabled: boolean }) =>
      api<{ preference: WorkingPreference }>(session, `${ROOT}/toggle`, { data: payload }),
    onSuccess: () => void refresh(),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api<{ deleted: boolean; id: string }>(session, `${ROOT}/delete`, { data: { id } }),
    onSuccess: () => void refresh(),
  });

  const setLearning = useMutation({
    mutationFn: (learning_enabled: boolean) =>
      api<{ workspace_id: string; learning_enabled: boolean }>(session, `${ROOT}/learning`, {
        data: { learning_enabled },
      }),
    onSuccess: () => void refresh(),
  });

  const extract = useMutation({
    mutationFn: () =>
      api<{ learned: WorkingPreference[]; learning_enabled: boolean }>(session, `${ROOT}/extract`, { data: {} }),
    onSuccess: () => void refresh(),
  });

  return { save, toggle, remove, setLearning, extract };
}
