import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { proofNotePinsKey, useProofNotePins, type ProofNotePinsSnapshot } from "./proofNotePins";

const workspace = "10000000-0000-4000-8000-000000000001";
const key = proofNotePinsKey("active", workspace);
const populated: ProofNotePinsSnapshot = {
  available: true,
  visible: true,
  pins: [
    {
      claim_id: "20000000-0000-4000-8000-000000000002",
      node_id: "goal",
      revision: "30000000-0000-4000-8000-000000000003",
      claim_title: "Fixture claim",
      node_title: "Fixture goal",
      status: "current",
    },
  ],
};

function openPins(client: QueryClient, session = "active") {
  return renderHook(() => useProofNotePins(session, workspace), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

afterEach(() => vi.unstubAllGlobals());

it("hides cached pins after a failed read until a successful refresh, leaving other sessions alone", async () => {
  let denied = false;
  const fetch = vi.fn(async () =>
    denied ? Response.json({ error: "unavailable" }, { status: 403 }) : Response.json(populated),
  );
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  const active = openPins(client);
  const other = openPins(client, "other");
  await waitFor(() => expect(active.result.current.snapshot).toEqual(populated));
  await waitFor(() => expect(other.result.current.snapshot).toEqual(populated));
  const refresh = () => act(() => client.invalidateQueries({ queryKey: ["proof-note-pins", "active"] }));
  denied = true;
  await refresh();
  await waitFor(() => expect(active.result.current.snapshot).toBeUndefined());
  expect(other.result.current.snapshot).toEqual(populated);
  denied = false;
  await refresh();
  await waitFor(() => expect(active.result.current.snapshot).toEqual(populated));
  expect(fetch).toHaveBeenCalledTimes(4);
});

it("waits for a new read before showing private pins on an immediate return to the map", async () => {
  const empty = { ...populated, pins: [] };
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(populated)).mockResolvedValueOnce(Response.json(empty));
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  const first = openPins(client);
  await waitFor(() => expect(first.result.current.snapshot).toEqual(populated));
  first.unmount();
  const reopened = openPins(client);
  expect(reopened.result.current.snapshot).toBeUndefined();
  await waitFor(() => expect(reopened.result.current.snapshot).toEqual(empty));
});

it("does not restore withdrawn pins from a save response that arrives after a fresh read", async () => {
  const withdrawn = { ...populated, pins: [] };
  let current = populated;
  let finish!: (response: Response) => void;
  const save = new Promise<Response>((resolve) => {
    finish = resolve;
  });
  vi.stubGlobal("fetch", (_path: string, init: RequestInit) =>
    init.method === "POST" ? save : Promise.resolve(Response.json(current)),
  );
  const client = new QueryClient();
  const { result } = openPins(client);
  await waitFor(() => expect(result.current.snapshot).toEqual(populated));
  const saving = result.current.change({ action: "visibility", visible: false });
  await waitFor(() => expect(result.current.busy).toBe(true));
  current = withdrawn;
  await act(() => client.invalidateQueries({ queryKey: key }));
  await waitFor(() => expect(result.current.snapshot).toEqual(withdrawn));
  current = { ...withdrawn, visible: false };
  await act(async () => {
    finish(Response.json({ ...populated, visible: false }));
    await saving;
  });
  await waitFor(() => expect(result.current.busy).toBe(false));
  expect(result.current.snapshot).toEqual(current);
});
