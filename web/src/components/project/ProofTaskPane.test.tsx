import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import "../../i18n";
import { modelConnectionsKey } from "../../api/modelConnections";
import en from "../../i18n/en.json";
import { ProofTaskPane } from "./ProofTaskPane";

const CLAIM = "11111111-1111-4111-8111-111111111111";
const SESSION = "local-session";
const MODELS = [
  {
    id: "22222222-2222-4222-8222-222222222222",
    provider: "codex-cli",
    model: "gpt-fixture",
    label: "Codex",
    fingerprint: "a".repeat(64),
    status: "connected",
  },
  {
    id: "33333333-3333-4333-8333-333333333333",
    provider: "claude-code",
    model: "sonnet",
    label: "Claude Code",
    fingerprint: "b".repeat(64),
    status: "connected",
  },
];

function openTask(external: boolean, local = false, proposition = "True") {
  const fetch = vi.fn(async (path: string, options?: RequestInit) => {
    if (path === "/api/model-connections") return Response.json({ connections: MODELS });
    if (path === "/api/proof-task/start" && options?.method === "POST") return Response.json({ policy_id: "signed" });
    if (path === "/api/proof-task?claim=" + CLAIM) {
      return Response.json({
        claim_id: CLAIM,
        title: "Exact public proposition",
        state: "ready",
        blocker: null,
        can_start: true,
        can_stop: false,
        local_model_allowed: local,
        external_model_allowed: external,
        scope: { token: "scope-token", proposition, basis: [], omitted_basis: 0 },
        decisions: [],
        policy: null,
        receipt: null,
        adopted: false,
      });
    }
    return Response.json({}, { status: 404 });
  });
  vi.stubGlobal("fetch", fetch);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <ProofTaskPane session={SESSION} claimId={CLAIM} />
    </QueryClientProvider>,
  );
  return { fetch, queryClient };
}

afterEach(() => vi.unstubAllGlobals());

it.each(MODELS)("passes only the selected $label connection after scope authorization", async (model) => {
  const { fetch } = openTask(true);
  const recipient = `${model.label} · ${model.model}`;
  const modelPicker = await screen.findByRole("button", { name: en.proofTask.modelConnection });
  expect(modelPicker.textContent).toBe(en.proofTask.noExternal);
  fireEvent.click(modelPicker);
  fireEvent.click(await screen.findByRole("option", { name: recipient }));
  expect(fetch).not.toHaveBeenCalledWith("/api/proof-task/start", expect.anything());
  fireEvent.change(screen.getByRole("combobox", { name: en.proofTask.externalRounds }), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText(en.review.reason), { target: { value: "Approve the shown public scope." } });
  const start = screen.getByRole<HTMLButtonElement>("button", { name: en.proofTask.start });
  expect(start.disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox", { name: new RegExp(recipient) }));
  fireEvent.click(start);
  await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/proof-task/start", expect.anything()));
  const post = fetch.mock.calls.find(([path]) => path === "/api/proof-task/start");
  expect(JSON.parse(String(post?.[1]?.body))).toEqual({
    claim_id: CLAIM,
    token: "scope-token",
    model_rounds: 2,
    reason: "Approve the shown public scope.",
    public_model: { id: model.id, fingerprint: model.fingerprint },
    confirm_external: true,
  });
});

it("requires a new approval if the chosen connection changes while the form is open", async () => {
  const { fetch, queryClient } = openTask(true);
  const model = MODELS[0]!;
  const picker = await screen.findByRole("button", { name: en.proofTask.modelConnection });
  fireEvent.click(picker);
  fireEvent.click(await screen.findByRole("option", { name: `${model.label} · ${model.model}` }));
  fireEvent.change(screen.getByLabelText(en.review.reason), {
    target: { value: "Authorize only the reviewed recipient." },
  });
  fireEvent.click(screen.getByRole("checkbox", { name: /I allow Codex/ }));
  const start = screen.getByRole<HTMLButtonElement>("button", { name: en.proofTask.start });
  expect(start.disabled).toBe(false);

  await act(async () => {
    queryClient.setQueryData(modelConnectionsKey(SESSION), {
      connections: [{ ...model, model: "changed-model", fingerprint: "c".repeat(64) }, MODELS[1]],
    });
  });
  const approval = await screen.findByRole<HTMLInputElement>("checkbox", { name: /Codex · changed-model/ });
  expect(approval.checked).toBe(false);
  expect(start.disabled).toBe(true);
  fireEvent.click(start);
  expect(fetch).not.toHaveBeenCalledWith("/api/proof-task/start", expect.anything());
});

it("does not load or display external models for a private or legacy proof scope", async () => {
  const { fetch } = openTask(false);
  expect(await screen.findByText(en.proofTask.programOnly)).toBeTruthy();
  expect(screen.queryByRole("button", { name: en.proofTask.modelConnection })).toBeNull();
  expect(fetch).not.toHaveBeenCalledWith("/api/model-connections", expect.anything());
});

it("bounds on-device route choices by the shared budget and resets consent when settings change", async () => {
  const { fetch } = openTask(false, true);
  const rounds = await screen.findByRole("combobox", { name: en.proofTask.modelRounds });
  const width = () => screen.queryByRole<HTMLSelectElement>("combobox", { name: en.proofTask.routeParallelism });
  const stall = () => screen.queryByRole<HTMLSelectElement>("combobox", { name: en.proofTask.routeStallLimit });
  expect(width()).toBeNull();
  fireEvent.change(rounds, { target: { value: "2" } });
  expect([...width()!.options].map(({ value }) => value)).toEqual(["1", "2"]);
  expect(stall()).toBeNull();
  fireEvent.change(width()!, { target: { value: "2" } });
  expect(stall()!.value).toBe("3");
  const consent = screen.getByRole<HTMLInputElement>("checkbox");
  fireEvent.click(consent);
  fireEvent.change(stall()!, { target: { value: "1" } });
  expect(consent.checked).toBe(false);
  fireEvent.change(rounds, { target: { value: "1" } });
  expect(width()).toBeNull();
  expect(stall()).toBeNull();
  fireEvent.change(rounds, { target: { value: "2" } });
  expect(width()!.value).toBe("1");
  expect(fetch).not.toHaveBeenCalledWith("/api/proof-task/start", expect.anything());
});

it("renders checker-wrapped Lean statements readably while keeping exact text reachable", async () => {
  const raw = "∀ (n : Nat), (\nn > 0\n) → (\nn + 1 > 1\n)";
  openTask(false, false, raw);
  const toggle = await screen.findByText(en.detail.showExactText);
  expect(document.querySelector(".lean-statement-block > pre")?.textContent).toBe(
    "∀ (n : Nat),\n  n > 0 →\n  n + 1 > 1",
  );
  fireEvent.click(toggle);
  expect(document.querySelector(".lean-statement-exact > pre")?.textContent).toBe(raw);
});
