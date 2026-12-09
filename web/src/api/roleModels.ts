import { useQuery } from "@tanstack/react-query";
import { api } from "./client";

export type ModelRoleId = "planning" | "proving" | "checking";

export type RoleModelsMap = Record<ModelRoleId, string | null>;

export type RoleModelsState = {
  roles: RoleModelsMap;
  revision: number;
  authorized_connections?: string[];
};

export function useRoleModels(session: string) {
  return useQuery({
    queryKey: ["role-models", session],
    queryFn: ({ signal }) => api<RoleModelsState>(session, "/api/role-models", { signal }),
    retry: false,
  });
}

export function saveRoleModels(
  session: string,
  body: { revision: number; roles: RoleModelsMap; confirm_external?: boolean },
) {
  return api<RoleModelsState>(session, "/api/role-models", { data: body });
}
