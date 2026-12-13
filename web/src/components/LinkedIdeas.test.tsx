// SPDX-License-Identifier: Apache-2.0
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { researchIssue, workspace } from "../../e2e/squad-run-fixture";
import { projectCanvasIdeasKey } from "../api/projectCanvas";
import { researchIssuesKey } from "../api/squadRuns";
import "../i18n";
import { ResearchIssuesPage } from "../pages/ResearchIssuesPage";
import { LinkedIdeas } from "./LinkedIdeas";

const offer = researchIssue.id;
const session = "test-session";
const active = { id: "10000000-0000-4000-8000-000000000001", title: "Active idea", linked_offer_ids: [offer] };
const archived = { ...active, id: "10000000-0000-4000-8000-000000000002", title: "Earlier idea", archived: true };
const unrelated = {
  ...active,
  id: "10000000-0000-4000-8000-000000000003",
  title: "Similar identifier",
  linked_offer_ids: ["00000000" + offer.slice(8)],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function open(client = new QueryClient(), project = workspace) {
  return (
    <QueryClientProvider client={client}>
      <LinkedIdeas session={session} workspace={project} offer={offer} />
    </QueryClientProvider>
  );
}

it("lists every directly linked idea, keeping archived entries read-only and navigation scoped", async () => {
  const fetch = vi.fn(async () =>
    Response.json({
      ideas: [unrelated, archived, { ...active, note: "Private note", linked_offer_ids: [workspace, offer] }],
    }),
  );
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  render(open(client));
  const link = await screen.findByRole("link", { name: active.title });
  expect(screen.getByText("Earlier idea (archived)")).toBeTruthy();
  expect(screen.getAllByRole("link")).toHaveLength(1);
  expect(screen.queryByText(unrelated.title)).toBeNull();
  expect(fetch).toHaveBeenCalledWith(
    "/api/project-canvas/ideas?include_archived=1",
    expect.objectContaining({ method: "GET" }),
  );
  expect(JSON.stringify(client.getQueriesData({}))).not.toContain("Private note");
  fireEvent.click(link);
  expect(window.history.state.mapIdea).toEqual({ workspace, idea: active.id, offer });
});

it("drops stale ideas on denial, refreshes after recovery and never carries them into another project", async () => {
  const denied = () => Response.json({ error: "forbidden" }, { status: 403 });
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ideas: [active] }))
    .mockResolvedValueOnce(denied())
    .mockResolvedValueOnce(Response.json({ ideas: [active] }))
    .mockResolvedValueOnce(denied());
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  const refresh = () => act(() => client.invalidateQueries({ queryKey: projectCanvasIdeasKey(session) }));
  const { rerender } = render(open(client));
  await screen.findByText(active.title);
  await refresh();
  await waitFor(() => expect(screen.queryByText(active.title)).toBeNull());
  await refresh();
  await screen.findByText(active.title);
  rerender(open(client, unrelated.id));
  expect(screen.queryByText(active.title)).toBeNull();
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
  expect(screen.queryByText(active.title)).toBeNull();
});

it("waits for a fresh read on a rapid return even with a warm cache", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ideas: [active] }))
    .mockImplementationOnce(() => new Promise(() => {}));
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const view = render(open(client));
  await screen.findByText(active.title);
  view.unmount();
  render(open(client));
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(screen.queryByText(active.title)).toBeNull();
});

it("reads ideas only after confirming both workspace identity and the exact issue", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const inboxKey = ["inbox", session];
  const issueKey = [...researchIssuesKey(session), workspace, "offer", offer];
  const identity = { review_identity: { workspace_id: workspace } };
  client.setQueryData(inboxKey, identity);
  client.setQueryData(issueKey, researchIssue);
  let matching = false;
  let authorized = true;
  const ideas = vi.fn(() => Response.json({ ideas: [active] }));
  vi.stubGlobal("fetch", async (path: string) => {
    if (path === "/api/inbox")
      return Response.json({
        workspace_events: { workspace_id: workspace },
        review_identity: { workspace_id: matching ? workspace : unrelated.id },
      });
    if (path.includes("/research-issues/"))
      return authorized
        ? Response.json({ issue: researchIssue })
        : Response.json({ error: "forbidden" }, { status: 403 });
    if (path.startsWith("/api/project-canvas/ideas")) return ideas();
    return Response.json({ available: false, runs: [], authorizations: [] });
  });
  render(
    <QueryClientProvider client={client}>
      <ResearchIssuesPage session={session} sub={"research-issues/offer/" + offer} onOpenClaim={vi.fn()} />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(client.getQueryState(issueKey)?.dataUpdateCount).toBe(2));
  await waitFor(() => expect(client.isFetching()).toBe(0));
  expect(ideas).not.toHaveBeenCalled();
  matching = true;
  await act(() => client.invalidateQueries({ queryKey: inboxKey }));
  await screen.findByText(active.title);
  authorized = false;
  await act(() => client.invalidateQueries({ queryKey: issueKey }));
  await waitFor(() => expect(screen.queryByText(active.title)).toBeNull());
  expect(ideas).toHaveBeenCalledTimes(1);
});
