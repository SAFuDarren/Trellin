import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import { workbenchSub } from "../shell/route";
import { LearningPage } from "./LearningPage";

const FIRST = "00000000-0000-4000-8000-000000000001";
const SECOND = "00000000-0000-4000-8000-000000000002";
const CLAIM = "00000000-0000-4000-8000-000000000003";
const INDEX = "/api/project-canvas/claims";
const FOREIGN = "00000000-0000-4000-8000-000000000004";
const claim = { id: CLAIM, title: "Fixture proof", status: "open", domain: "lean-core" };
const full = (workspace: string) => `/api/v1/workspaces/${workspace}/claims`;
const graph = (statement: string) => ({
  claim: { ...claim, statement_id: "statement" },
  nodes: [{ id: "goal", kind: "goal", title: claim.title, formalization: statement }],
  edges: [],
});

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Learning authorization", () => {
  it("keeps the same claim ID isolated by session and workspace and respects graph prefix invalidation", async () => {
    const fetch = vi.fn(async (path: string, init: RequestInit) => {
      const session = new Headers(init.headers).get("X-RM-Session");
      if (path === INDEX) return Response.json({ claims: [claim] });
      const statement = `Fixture scoped to ${session}, ${path.startsWith(full(FIRST)) ? "first" : "second"} project`;
      return Response.json(graph(statement));
    });
    vi.stubGlobal("fetch", fetch);
    const client = new QueryClient();
    const show = (session: string, workspace: string) => (
      <QueryClientProvider client={client}>
        <LearningPage session={session} workspace={workspace} workspaceLoading={false} sub="" />
      </QueryClientProvider>
    );
    const first = "Fixture scoped to one, first project";
    const second = "Fixture scoped to one, second project";
    const third = "Fixture scoped to two, second project";
    const view = render(show("one", FIRST));
    await screen.findByText(first);
    view.rerender(show("one", SECOND));
    expect(screen.queryByText(first)).toBeNull();
    await screen.findByText(second);
    view.rerender(show("two", SECOND));
    expect(screen.queryByText(second)).toBeNull();
    await screen.findByText(third);
    await client.invalidateQueries({ queryKey: ["graph", CLAIM] });
    await waitFor(() => {
      expect(fetch.mock.calls.filter(([path]) => path === `${full(SECOND)}/${CLAIM}/graph`)).toHaveLength(3);
    });
  });

  it("lists older proofs past the 100-claim recent snapshot", async () => {
    const recent = Array.from({ length: 100 }, (_, index) => ({
      ...claim,
      id: `00000000-0000-4000-8000-${String(1000 + index).padStart(12, "0")}`,
      title: `Recent proof ${index + 1}`,
    }));
    const older = { ...claim, title: "Earlier proof beyond the recent snapshot" };
    const fetch = vi.fn(async (path: string) => {
      if (path === INDEX) return Response.json({ claims: [...recent, older] });
      return Response.json({
        ...graph("Earlier recorded proposition"),
        claim: { ...older, statement_id: "statement" },
      });
    });
    vi.stubGlobal("fetch", fetch);

    showDeepLink(CLAIM);
    const choice = await screen.findByRole("option", { name: older.title });
    expect((choice as HTMLOptionElement).selected).toBe(true);
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(101));
    expect(await screen.findByText("Earlier recorded proposition")).toBeTruthy();
    expect(fetch).toHaveBeenCalledWith(`${full(FIRST)}/${CLAIM}/graph`, expect.anything());
  });

  it("restores a valid direct graph address before the same-workspace index finishes", async () => {
    const fetch = vi.fn((path: string) => {
      if (path === INDEX) return new Promise<Response>(() => {});
      return Promise.resolve(Response.json(graph("Direct frozen proposition")));
    });
    vi.stubGlobal("fetch", fetch);

    showDeepLink(CLAIM);
    expect(await screen.findByText("Direct frozen proposition")).toBeTruthy();
    expect(screen.getByRole("option", { name: claim.title })).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("region", { name: "Proof overview" })).toBe(document.activeElement));
    expect(fetch).toHaveBeenCalledWith(`${full(FIRST)}/${CLAIM}/graph`, expect.anything());
  });

  it.each([
    ["denied", null],
    ["mismatched claim", { id: CLAIM }],
    ["outside Lean", { domain: "other" }],
    ["without a frozen statement", { statement_id: null }],
    ["archived", { status: "archived" }],
  ])("rejects a %s result for a direct claim address", async (_, override) => {
    const fetch = vi.fn(async (path: string) => {
      if (path === INDEX) return Response.json({ claims: [claim] });
      const record = graph("Unreachable proof text");
      return override
        ? Response.json({ ...record, claim: { ...record.claim, id: FOREIGN, title: "Unreachable title", ...override } })
        : Response.json({ error: "Unavailable" }, { status: 403 });
    });
    vi.stubGlobal("fetch", fetch);

    showDeepLink(FOREIGN);
    expect((await screen.findByRole("alert")).textContent).toContain("unavailable in the current project");
    expect(screen.queryByText("Unreachable proof text")).toBeNull();
    expect(screen.queryByRole("option", { name: "Unreachable title" })).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch).toHaveBeenCalledWith(`${full(FIRST)}/${FOREIGN}/graph`, expect.anything());
  });
});

function showDeepLink(claimId: string) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <LearningPage
        session="fixture"
        workspace={FIRST}
        workspaceLoading={false}
        sub={workbenchSub({ claimId, nodeId: "goal" })}
      />
    </QueryClientProvider>,
  );
}
