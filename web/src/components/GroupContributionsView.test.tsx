// SPDX-License-Identifier: Apache-2.0
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import "../i18n";
import { setLanguage } from "../i18n";
import type {
  ContributionDetailResponse,
  ContributionGroup,
  ContributionGroupBy,
  ContributionItem,
  ContributionKind,
  ContributionsResponse,
} from "../api/groupContributions";
import { GroupContributionsView } from "./GroupContributionsView";

const WORKSPACE_ID = "45300000-0000-4000-8000-000000000001";
const ALICE_ID = "45300000-0000-4000-8000-000000000011";
const BOB_ID = "45300000-0000-4000-8000-000000000012";
const CAROL_ID = "45300000-0000-4000-8000-000000000013";
const RUNTIME_ID = "45300000-0000-4000-8000-000000000021";
const WORK_ID = "45300000-0000-4000-8000-000000000031";
const CLAIM_ID = "45300000-0000-4000-8000-000000000041";

const FIXTURE_ITEMS: ContributionItem[] = [
  {
    id: "execution:att-1",
    source_id: "att-1",
    kind: "execution",
    state: "active",
    member: { user_id: ALICE_ID, email: "alice@example.org", display_name: "Alice" },
    agent: { runtime_id: RUNTIME_ID, label: "Alice Lean Runtime", capabilities: { lean: "4.19.0", python: true } },
    work_item: { id: WORK_ID, title: "Prove spectral gap bound", status: "done", spec_sha256: "a".repeat(64) },
    claim: { id: CLAIM_ID, title: "Spectral gap lemma", status: "open", contract_sha256: "b".repeat(64) },
    audience: "workspace",
    occurred_at: "2026-08-10T10:00:00Z",
    summary: "Completed spectral gap proof draft",
    repeat_count: 1,
    retry_count: 1,
    imported: false,
    version: {
      attempt_id: "att-1",
      task_id: "task-1",
      lease_generation: 2,
      input_sha256: "1".repeat(64),
      result_sha256: "2".repeat(64),
      attachment_id: "file-1",
      receipt_sha256: "3".repeat(64),
      evidence_sha256: null,
      review_id: null,
      import_id: null,
      manifest_sha256: null,
      source_database_id: null,
      source_workspace_id: null,
    },
    target: {
      resource_type: "work_item",
      resource_id: WORK_ID,
      href: `/api/group/v1/workspaces/${WORKSPACE_ID}/work-items/${WORK_ID}`,
      version_digest: "2".repeat(64),
      detail_href: `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/execution/att-1`,
    },
  },
  {
    id: "proof_verification:att-1",
    source_id: "att-1",
    kind: "proof_verification",
    state: "active",
    member: { user_id: ALICE_ID, email: "alice@example.org", display_name: "Alice" },
    agent: { runtime_id: RUNTIME_ID, label: "Alice Lean Runtime", capabilities: { lean: "4.19.0" } },
    work_item: { id: WORK_ID, title: "Prove spectral gap bound", status: "done", spec_sha256: "a".repeat(64) },
    claim: { id: CLAIM_ID, title: "Spectral gap lemma", status: "open", contract_sha256: "b".repeat(64) },
    audience: "workspace",
    occurred_at: "2026-08-10T10:02:00Z",
    summary: "Verified Lean 4.19 receipt for spectral gap bound",
    repeat_count: 1,
    retry_count: 1,
    imported: false,
    version: {
      attempt_id: "att-1",
      task_id: "task-1",
      lease_generation: 2,
      input_sha256: "1".repeat(64),
      result_sha256: "2".repeat(64),
      attachment_id: "file-1",
      receipt_sha256: "3".repeat(64),
      evidence_sha256: null,
      review_id: null,
      import_id: null,
      manifest_sha256: null,
      source_database_id: null,
      source_workspace_id: null,
    },
    target: {
      resource_type: "work_item",
      resource_id: WORK_ID,
      href: `/api/group/v1/workspaces/${WORKSPACE_ID}/work-items/${WORK_ID}`,
      version_digest: "3".repeat(64),
      detail_href: `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/proof_verification/att-1`,
    },
  },
  {
    id: "review:rev-2",
    source_id: "rev-2",
    kind: "review",
    state: "active",
    member: { user_id: BOB_ID, email: "bob@example.org", display_name: "Bob" },
    agent: null,
    work_item: { id: WORK_ID, title: "Prove spectral gap bound", status: "done", spec_sha256: "a".repeat(64) },
    claim: { id: CLAIM_ID, title: "Spectral gap lemma", status: "open", contract_sha256: "b".repeat(64) },
    audience: "workspace",
    occurred_at: "2026-08-10T11:00:00Z",
    summary: "Reviewed spectral gap proof and verified constants",
    repeat_count: 1,
    retry_count: 0,
    imported: false,
    version: {
      attempt_id: null,
      task_id: null,
      lease_generation: null,
      input_sha256: null,
      result_sha256: null,
      attachment_id: null,
      receipt_sha256: null,
      evidence_sha256: "4".repeat(64),
      review_id: "rev-2",
      import_id: null,
      manifest_sha256: null,
      source_database_id: null,
      source_workspace_id: null,
    },
    target: {
      resource_type: "review",
      resource_id: "rev-2",
      href: `/api/group/v1/workspaces/${WORKSPACE_ID}/reviews/rev-2`,
      version_digest: "4".repeat(64),
      detail_href: `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/review/rev-2`,
    },
  },
  {
    id: "acceptance:rev-2",
    source_id: "rev-2",
    kind: "acceptance",
    state: "active",
    member: { user_id: BOB_ID, email: "bob@example.org", display_name: "Bob" },
    agent: null,
    work_item: { id: WORK_ID, title: "Prove spectral gap bound", status: "done", spec_sha256: "a".repeat(64) },
    claim: { id: CLAIM_ID, title: "Spectral gap lemma", status: "open", contract_sha256: "b".repeat(64) },
    audience: "workspace",
    occurred_at: "2026-08-10T11:00:00Z",
    summary: "Accepted spectral gap proof into shared workspace",
    repeat_count: 1,
    retry_count: 0,
    imported: false,
    version: {
      attempt_id: null,
      task_id: null,
      lease_generation: null,
      input_sha256: null,
      result_sha256: null,
      attachment_id: null,
      receipt_sha256: null,
      evidence_sha256: "4".repeat(64),
      review_id: "rev-2",
      import_id: null,
      manifest_sha256: null,
      source_database_id: null,
      source_workspace_id: null,
    },
    target: {
      resource_type: "review",
      resource_id: "rev-2",
      href: `/api/group/v1/workspaces/${WORKSPACE_ID}/reviews/rev-2`,
      version_digest: "4".repeat(64),
      detail_href: `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/acceptance/rev-2`,
    },
  },
  {
    id: "review:rev-1",
    source_id: "rev-1",
    kind: "review",
    state: "superseded",
    member: { user_id: BOB_ID, email: "bob@example.org", display_name: "Bob" },
    agent: null,
    work_item: { id: WORK_ID, title: "Prove spectral gap bound", status: "done", spec_sha256: "a".repeat(64) },
    claim: { id: CLAIM_ID, title: "Spectral gap lemma", status: "open", contract_sha256: "b".repeat(64) },
    audience: "workspace",
    occurred_at: "2026-08-10T09:15:00Z",
    summary: "Returned earlier draft for missing boundary case",
    repeat_count: 1,
    retry_count: 0,
    imported: false,
    version: {
      attempt_id: null,
      task_id: null,
      lease_generation: null,
      input_sha256: null,
      result_sha256: null,
      attachment_id: null,
      receipt_sha256: null,
      evidence_sha256: "5".repeat(64),
      review_id: "rev-1",
      import_id: null,
      manifest_sha256: null,
      source_database_id: null,
      source_workspace_id: null,
    },
    target: {
      resource_type: "review",
      resource_id: "rev-1",
      href: `/api/group/v1/workspaces/${WORKSPACE_ID}/reviews/rev-1`,
      version_digest: "5".repeat(64),
      detail_href: `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/review/rev-1`,
    },
  },
  {
    id: "sharing:imp-1",
    source_id: "imp-1",
    kind: "sharing",
    state: "archived",
    member: { user_id: CAROL_ID, email: "carol@example.org", display_name: "Carol" },
    agent: null,
    work_item: null,
    claim: { id: "claim-archived", title: "Archived baseline notes", status: "archived", contract_sha256: null },
    audience: "workspace",
    occurred_at: "2026-08-09T08:00:00Z",
    summary: "Imported baseline project snapshot",
    repeat_count: 2,
    retry_count: 0,
    imported: true,
    version: {
      attempt_id: null,
      task_id: null,
      lease_generation: null,
      input_sha256: null,
      result_sha256: null,
      attachment_id: null,
      receipt_sha256: null,
      evidence_sha256: null,
      review_id: null,
      import_id: "imp-1",
      manifest_sha256: "6".repeat(64),
      source_database_id: "db-local-01",
      source_workspace_id: "ws-local-01",
    },
    target: {
      resource_type: "import",
      resource_id: "imp-1",
      href: `/api/group/v1/workspaces/${WORKSPACE_ID}/imports/imp-1`,
      version_digest: "6".repeat(64),
      detail_href: `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/sharing/imp-1`,
    },
  },
];

function summarizeCounts(items: ContributionItem[]) {
  const counts = {
    execution: 0,
    proof_verification: 0,
    review: 0,
    acceptance: 0,
    sharing: 0,
    total: items.length,
  };
  for (const item of items) counts[item.kind] += 1;
  return counts;
}

function buildGroups(items: ContributionItem[], groupBy: ContributionGroupBy): ContributionGroup[] {
  if (groupBy === "none") return [];
  const buckets = new Map<string, { label: string; items: ContributionItem[] }>();
  for (const item of items) {
    let key = "unassigned";
    let label = "Unassigned";
    if (groupBy === "member") {
      key = item.member?.user_id ?? "unassigned";
      label = item.member?.display_name ?? "Unassigned";
    } else if (groupBy === "agent") {
      key = item.agent?.runtime_id ?? "human";
      label = item.agent?.label ?? "Human / no runtime";
    } else if (groupBy === "work") {
      key = item.work_item?.id ?? item.claim?.id ?? "workspace";
      label = item.work_item?.title ?? item.claim?.title ?? "Workspace";
    }
    const existing = buckets.get(key);
    if (existing) existing.items.push(item);
    else buckets.set(key, { label, items: [item] });
  }
  return [...buckets.entries()].map(([key, bucket]) => ({
    key,
    label: bucket.label,
    counts: summarizeCounts(bucket.items),
    item_ids: bucket.items.map((item) => item.id),
  }));
}

function buildDetail(item: ContributionItem): ContributionDetailResponse {
  if (item.kind === "execution" || item.kind === "proof_verification") {
    return {
      contribution: item,
      evidence: {
        attempt: {
          id: "att-1",
          task_id: "task-1",
          runtime_id: RUNTIME_ID,
          status: "completed",
          lease_generation: 2,
          input_sha256: "1".repeat(64),
          result_sha256: "2".repeat(64),
          result_attachment_id: "file-1",
          receipt_sha256: "3".repeat(64),
          verified: true,
          lean_version: "4.19.0",
          started_at: "2026-08-10T09:50:00Z",
          completed_at: "2026-08-10T10:00:00Z",
        },
        attachment: {
          id: "file-1",
          filename: "spectral_gap.lean",
          content_type: "text/plain",
          byte_size: 4096,
          content_sha256: "7".repeat(64),
          audience: "workspace",
          created_at: "2026-08-10T10:00:00Z",
        },
      },
    };
  }
  if (item.kind === "review" || item.kind === "acceptance") {
    return {
      contribution: item,
      evidence: {
        review: {
          id: item.source_id,
          claim_id: CLAIM_ID,
          work_item_id: WORK_ID,
          reviewer_user_id: BOB_ID,
          decision: item.source_id === "rev-1" ? "return" : "approve",
          reason: item.source_id === "rev-1" ? "Add boundary case proof" : "Constants and Lean receipt match",
          evidence_sha256: item.version.evidence_sha256,
          audience: "workspace",
          created_at: item.occurred_at,
        },
      },
    };
  }
  return {
    contribution: item,
    evidence: {
      import: {
        id: "imp-1",
        source_database_id: "db-local-01",
        source_workspace_id: "ws-local-01",
        source_workspace_title: "Spectral Baseline Project",
        manifest_sha256: "6".repeat(64),
        imported_by: CAROL_ID,
        claim_count: 3,
        dependency_count: 2,
        attachment_count: 4,
        review_count: 1,
        created_at: item.occurred_at,
      },
    },
  };
}

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <GroupContributionsView />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  window.sessionStorage.clear();
});

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
  await setLanguage("en");
});

it("discovers workspaces, groups by member/agent/work, toggles history, and loads exact-version detail", async () => {
  const requestedUrls: string[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const rawUrl = String(input);
    requestedUrls.push(rawUrl);
    const headers = init?.headers as Record<string, string> | undefined;
    expect(headers?.Authorization).toBe("Bearer tok-alice");

    const parsed = new URL(rawUrl, "https://local.test");
    if (parsed.pathname === "/api/group/v1/workspaces") {
      return Response.json({
        workspaces: [{ id: WORKSPACE_ID, slug: "lab-alpha", title: "Lab Alpha", description: null, role: "member" }],
      });
    }
    if (parsed.pathname === `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions`) {
      const groupBy = (parsed.searchParams.get("group_by") ?? "none") as ContributionGroupBy;
      const kind = parsed.searchParams.get("kind") as ContributionKind | null;
      const includeArchived = parsed.searchParams.get("include_archived") === "1";
      const includeSuperseded = parsed.searchParams.get("include_superseded") === "1";
      const filtered = FIXTURE_ITEMS.filter((item) => {
        if (!includeArchived && item.state === "archived") return false;
        if (!includeSuperseded && item.state === "superseded") return false;
        if (kind && item.kind !== kind) return false;
        return true;
      });
      const payload: ContributionsResponse = {
        workspace_id: WORKSPACE_ID,
        group_by: groupBy,
        counts: summarizeCounts(filtered),
        groups: buildGroups(filtered, groupBy),
        items: filtered,
      };
      return Response.json(payload);
    }
    const detailMatch = parsed.pathname.match(
      new RegExp(`^/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/([^/]+)/([^/]+)$`),
    );
    if (detailMatch) {
      const [, kind, sourceId] = detailMatch;
      const found = FIXTURE_ITEMS.find((item) => item.kind === kind && item.source_id === sourceId);
      if (!found) return Response.json({ error: "not_found" }, { status: 404 });
      return Response.json(buildDetail(found));
    }
    throw new Error(`Unexpected URL ${rawUrl}`);
  });
  vi.stubGlobal("fetch", fetchMock);

  renderView();
  fireEvent.change(screen.getByLabelText("Session token"), { target: { value: "tok-alice" } });
  fireEvent.click(screen.getByRole("button", { name: "Load workspaces" }));
  await screen.findByRole("button", { name: "Lab Alpha" });
  fireEvent.click(screen.getByRole("button", { name: "Open contributions" }));

  // Grouped by member by default: Alice + Bob sections visible, exact-version detail auto-loaded for first item.
  await screen.findByRole("region", { name: "Alice" });
  expect(screen.getByRole("region", { name: "Bob" })).toBeTruthy();
  await screen.findByText("spectral_gap.lean");
  expect(screen.getByText("4.19.0")).toBeTruthy();
  expect(screen.getAllByText("1 retry")).toHaveLength(2);
  expect(screen.getAllByText("2".repeat(64)).length).toBeGreaterThanOrEqual(1);

  // Switch grouping to By Agent and By work item.
  fireEvent.click(screen.getByRole("tab", { name: "By Agent" }));
  await screen.findByRole("region", { name: "Alice Lean Runtime" });

  fireEvent.click(screen.getByRole("tab", { name: "By work item" }));
  await screen.findByRole("region", { name: "Prove spectral gap bound" });

  // Toggle superseded & archived history to inspect Bob's superseded review and Carol's imported sharing record.
  fireEvent.click(screen.getByRole("button", { name: "Show superseded" }));
  await screen.findByText("Returned earlier draft for missing boundary case");

  fireEvent.click(screen.getByRole("button", { name: "Show archived" }));
  const sharingSummary = await screen.findByText("Imported baseline project snapshot");
  fireEvent.click(sharingSummary);

  await screen.findByText("Spectral Baseline Project");
  expect(screen.getByText("3 claims · 2 links · 4 attachments · 1 reviews")).toBeTruthy();
  expect(screen.getAllByText("6".repeat(64)).length).toBeGreaterThanOrEqual(1);

  // Click Bob's acceptance row and verify review evidence renders.
  fireEvent.click(screen.getByText("Accepted spectral gap proof into shared workspace"));
  await screen.findByText("Constants and Lean receipt match");

  expect(requestedUrls.some((url) => url.includes("group_by=agent"))).toBe(true);
  expect(requestedUrls.some((url) => url.includes("include_archived=1"))).toBe(true);
  expect(requestedUrls.some((url) => url.includes("include_superseded=1"))).toBe(true);
});

it("handles withheld detail records (404) and renders cleanly in Simplified Chinese", async () => {
  await setLanguage("zh-CN");
  window.sessionStorage.setItem(
    "trellin.group.connection.v1",
    JSON.stringify({
      baseUrl: "",
      sessionToken: "tok-member",
      workspaceId: WORKSPACE_ID,
      workspaceTitle: "测试工作区",
    }),
  );

  const activeOnly = FIXTURE_ITEMS.filter((item) => item.state === "active");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const parsed = new URL(String(input), "https://local.test");
      if (parsed.pathname === `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions`) {
        return Response.json({
          workspace_id: WORKSPACE_ID,
          group_by: "member",
          counts: summarizeCounts(activeOnly),
          groups: buildGroups(activeOnly, "member"),
          items: activeOnly,
        } satisfies ContributionsResponse);
      }
      if (parsed.pathname.includes("/contributions/execution/att-1")) {
        return Response.json({ error: "not_found", message: "withheld" }, { status: 404 });
      }
      return Response.json(buildDetail(activeOnly[2]!));
    }),
  );

  renderView();
  await screen.findByText("测试工作区");
  expect(screen.getByRole("tab", { name: "按成员" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "按 Agent" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "按工作项" })).toBeTruthy();

  const detail = await screen.findByRole("complementary", { name: "贡献溯源详情" });
  await within(detail).findByText("当前权限下无法查看此记录");
  expect(within(detail).queryByText("spectral_gap.lean")).toBeNull();

  // Disconnect clears sessionStorage and returns to the connection form.
  fireEvent.click(screen.getByRole("button", { name: "断开连接" }));
  await waitFor(() => expect(screen.getByText("连接共享工作区")).toBeTruthy());
  expect(window.sessionStorage.getItem("trellin.group.connection.v1")).toBeNull();
});
