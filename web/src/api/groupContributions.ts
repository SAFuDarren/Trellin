// SPDX-License-Identifier: Apache-2.0
import { useQuery } from "@tanstack/react-query";

export type ContributionKind = "execution" | "proof_verification" | "review" | "acceptance" | "sharing";
export type ContributionGroupBy = "none" | "member" | "agent" | "work";
export type ContributionState = "active" | "superseded" | "archived";
export type ContributionAudience = "workspace" | "private" | "reviewers";

export const CONTRIBUTION_KINDS: readonly ContributionKind[] = [
  "execution",
  "proof_verification",
  "review",
  "acceptance",
  "sharing",
];

export const CONTRIBUTION_GROUP_BY: readonly ContributionGroupBy[] = ["none", "member", "agent", "work"];

export type ContributionCounts = Record<ContributionKind, number> & {
  total: number;
};

export type ContributionMember = {
  user_id: string;
  email: string | null;
  display_name: string | null;
};

export type ContributionAgent = {
  runtime_id: string;
  label: string | null;
  capabilities: Record<string, unknown>;
};

export type ContributionWorkItem = {
  id: string;
  title: string | null;
  status: string | null;
  spec_sha256: string | null;
};

export type ContributionClaim = {
  id: string;
  title: string | null;
  status: string | null;
  contract_sha256: string | null;
};

export type ContributionVersion = {
  attempt_id: string | null;
  task_id: string | null;
  lease_generation: number | null;
  input_sha256: string | null;
  result_sha256: string | null;
  attachment_id: string | null;
  receipt_sha256: string | null;
  evidence_sha256: string | null;
  review_id: string | null;
  import_id: string | null;
  manifest_sha256: string | null;
  source_database_id: string | null;
  source_workspace_id: string | null;
};

export type ContributionTarget = {
  resource_type: string;
  resource_id: string;
  href: string;
  version_digest: string | null;
  detail_href: string;
};

export type ContributionItem = {
  id: string;
  source_id: string;
  kind: ContributionKind;
  state: ContributionState;
  member: ContributionMember | null;
  agent: ContributionAgent | null;
  work_item: ContributionWorkItem | null;
  claim: ContributionClaim | null;
  audience: ContributionAudience;
  occurred_at: string | null;
  summary: string;
  repeat_count: number;
  retry_count: number;
  imported: boolean;
  version: ContributionVersion;
  target: ContributionTarget;
};

export type ContributionGroup = {
  key: string;
  label: string;
  counts: ContributionCounts;
  item_ids: string[];
};

export type ContributionsResponse = {
  workspace_id: string;
  group_by: ContributionGroupBy;
  counts: ContributionCounts;
  groups: ContributionGroup[];
  items: ContributionItem[];
};

export type AttemptEvidence = {
  id: string;
  task_id: string;
  runtime_id: string | null;
  status: string;
  lease_generation: number | null;
  input_sha256: string | null;
  result_sha256: string | null;
  result_attachment_id: string | null;
  receipt_sha256: string | null;
  verified: boolean;
  lean_version: string | null;
  started_at: string | null;
  completed_at: string | null;
};

export type AttachmentEvidence = {
  id: string;
  filename: string;
  content_type: string | null;
  byte_size: number;
  content_sha256: string;
  audience: ContributionAudience;
  created_at: string | null;
};

export type ReviewEvidence = {
  id: string;
  claim_id: string | null;
  work_item_id: string | null;
  reviewer_user_id: string | null;
  decision: string;
  reason: string;
  evidence_sha256: string | null;
  audience: ContributionAudience;
  created_at: string | null;
};

export type ImportEvidence = {
  id: string;
  source_database_id: string;
  source_workspace_id: string | null;
  source_workspace_title: string | null;
  manifest_sha256: string;
  imported_by: string | null;
  claim_count: number;
  dependency_count: number;
  attachment_count: number;
  review_count: number;
  created_at: string | null;
};

export type ContributionEvidence = {
  attempt?: AttemptEvidence;
  attachment?: AttachmentEvidence;
  review?: ReviewEvidence;
  import?: ImportEvidence;
};

export type ContributionDetailResponse = {
  contribution: ContributionItem;
  evidence: ContributionEvidence;
};

export type GroupWorkspaceSummary = {
  id: string;
  slug: string;
  title: string;
  description: string | null;
  role: string;
};

export type GroupConnection = {
  baseUrl: string;
  sessionToken: string;
  workspaceId: string;
  workspaceTitle?: string;
};

export type ContributionFilters = {
  groupBy: ContributionGroupBy;
  kind?: ContributionKind;
  memberId?: string;
  runtimeId?: string;
  workItemId?: string;
  claimId?: string;
  includeArchived: boolean;
  includeSuperseded: boolean;
};

export class GroupApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "GroupApiError";
    this.status = status;
    this.code = code;
  }
}

const STORAGE_KEY = "trellin.group.connection.v1";

export function normalizeGroupBaseUrl(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  return trimmed.replace(/\/+$/, "");
}

export function loadGroupConnection(): GroupConnection | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<GroupConnection>;
    if (typeof parsed.sessionToken !== "string" || !parsed.sessionToken.trim()) return null;
    if (typeof parsed.workspaceId !== "string" || !parsed.workspaceId.trim()) return null;
    return {
      baseUrl: typeof parsed.baseUrl === "string" ? normalizeGroupBaseUrl(parsed.baseUrl) : "",
      sessionToken: parsed.sessionToken.trim(),
      workspaceId: parsed.workspaceId.trim(),
      workspaceTitle: typeof parsed.workspaceTitle === "string" ? parsed.workspaceTitle : undefined,
    };
  } catch {
    return null;
  }
}

export function saveGroupConnection(connection: GroupConnection): void {
  try {
    window.sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        baseUrl: normalizeGroupBaseUrl(connection.baseUrl),
        sessionToken: connection.sessionToken.trim(),
        workspaceId: connection.workspaceId.trim(),
        workspaceTitle: connection.workspaceTitle?.trim() || undefined,
      }),
    );
  } catch {
    // Ignore storage quota or sandbox restrictions.
  }
}

export function clearGroupConnection(): void {
  try {
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Ignore storage restrictions.
  }
}

async function groupFetch<T>(baseUrl: string, token: string, path: string, signal?: AbortSignal): Promise<T> {
  const url = `${normalizeGroupBaseUrl(baseUrl)}${path}`;
  const response = await fetch(url, {
    method: "GET",
    headers: {
      Accept: "application/json",
      Authorization: `Bearer ${token.trim()}`,
    },
    signal,
  });
  if (!response.ok) {
    let code = "request_failed";
    let message = response.statusText || `HTTP ${response.status}`;
    try {
      const payload = (await response.json()) as { error?: string; message?: string };
      if (typeof payload.error === "string" && payload.error) code = payload.error;
      if (typeof payload.message === "string" && payload.message) message = payload.message;
    } catch {
      // Fall back to HTTP status text when body is not JSON.
    }
    throw new GroupApiError(response.status, code, message);
  }
  return (await response.json()) as T;
}

export async function fetchGroupWorkspaces(
  baseUrl: string,
  sessionToken: string,
  signal?: AbortSignal,
): Promise<GroupWorkspaceSummary[]> {
  const payload = await groupFetch<{ workspaces?: GroupWorkspaceSummary[] }>(
    baseUrl,
    sessionToken,
    "/api/group/v1/workspaces",
    signal,
  );
  return Array.isArray(payload.workspaces) ? payload.workspaces : [];
}

export function buildContributionsPath(workspaceId: string, filters: ContributionFilters): string {
  const params = new URLSearchParams();
  params.set("group_by", filters.groupBy);
  if (filters.kind) params.set("kind", filters.kind);
  if (filters.memberId) params.set("member_id", filters.memberId);
  if (filters.runtimeId) params.set("runtime_id", filters.runtimeId);
  if (filters.workItemId) params.set("work_item_id", filters.workItemId);
  if (filters.claimId) params.set("claim_id", filters.claimId);
  if (filters.includeArchived) params.set("include_archived", "1");
  if (filters.includeSuperseded) params.set("include_superseded", "1");
  const encodedWorkspace = encodeURIComponent(workspaceId.trim());
  return `/api/group/v1/workspaces/${encodedWorkspace}/contributions?${params.toString()}`;
}

export function fetchGroupContributions(
  connection: GroupConnection,
  filters: ContributionFilters,
  signal?: AbortSignal,
): Promise<ContributionsResponse> {
  return groupFetch<ContributionsResponse>(
    connection.baseUrl,
    connection.sessionToken,
    buildContributionsPath(connection.workspaceId, filters),
    signal,
  );
}

export function fetchGroupContributionDetail(
  connection: GroupConnection,
  kind: ContributionKind,
  sourceId: string,
  signal?: AbortSignal,
): Promise<ContributionDetailResponse> {
  const encodedWorkspace = encodeURIComponent(connection.workspaceId.trim());
  const encodedKind = encodeURIComponent(kind);
  const encodedSource = encodeURIComponent(sourceId);
  return groupFetch<ContributionDetailResponse>(
    connection.baseUrl,
    connection.sessionToken,
    `/api/group/v1/workspaces/${encodedWorkspace}/contributions/${encodedKind}/${encodedSource}`,
    signal,
  );
}

export function useGroupContributions(connection: GroupConnection | null, filters: ContributionFilters) {
  return useQuery({
    queryKey: [
      "group-contributions",
      connection?.baseUrl ?? "",
      connection?.workspaceId ?? "",
      filters.groupBy,
      filters.kind ?? "",
      filters.memberId ?? "",
      filters.runtimeId ?? "",
      filters.workItemId ?? "",
      filters.claimId ?? "",
      filters.includeArchived,
      filters.includeSuperseded,
    ],
    enabled: Boolean(connection?.sessionToken && connection?.workspaceId),
    retry: false,
    queryFn: ({ signal }) => fetchGroupContributions(connection!, filters, signal),
  });
}

export function useGroupContributionDetail(
  connection: GroupConnection | null,
  selection: { kind: ContributionKind; sourceId: string } | null,
) {
  return useQuery({
    queryKey: [
      "group-contribution-detail",
      connection?.baseUrl ?? "",
      connection?.workspaceId ?? "",
      selection?.kind ?? "",
      selection?.sourceId ?? "",
    ],
    enabled: Boolean(connection?.sessionToken && connection?.workspaceId && selection),
    retry: false,
    queryFn: ({ signal }) => fetchGroupContributionDetail(connection!, selection!.kind, selection!.sourceId, signal),
  });
}
