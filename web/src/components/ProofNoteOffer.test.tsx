import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import "../i18n";
import en from "../i18n/en.json";
import { OfferRecovery, ProofNoteOffer } from "./ProofNoteOffer";

const labels = en.proofOffer;
const workspace = "11111111-1111-4111-8111-111111111111";
const claim = "22222222-2222-4222-8222-222222222222";
const note = { claim_id: claim, node_id: "goal:" + claim, draft_revision: "33333333-3333-4333-8333-333333333333" };
const endpoint = "/api/v1/workspaces/" + workspace + "/research-issues";
const direction = {
  title: "Check the initial assumption",
  deliverable: "An independently repeatable check",
  acceptance_criteria: "Account for each fixture case",
  required_capabilities: ["lean.check", "work.read"],
  proof_note: note,
};
const question = "Does the initial assumption hold?";
const byButton = (name: string) => screen.getByRole<HTMLButtonElement>("button", { name });
const change = (name: string, value: string) =>
  fireEvent.change(screen.getByRole("textbox", { name }), { target: { value } });

function populate(title = direction.title) {
  change(labels.title, title);
  change(labels.deliverable, direction.deliverable);
  change(labels.acceptance, direction.acceptance_criteria);
  change(labels.capabilities, "work.read, lean.check");
}

function start(reload = vi.fn()) {
  const view = render(<ProofNoteOffer session="fixture" workspace={workspace} note={note} onReload={reload} />);
  fireEvent.click(byButton(labels.open));
  populate();
  return view;
}

afterEach(() => {
  window.sessionStorage.clear();
  vi.unstubAllGlobals();
});

it("previews exact saved notes, retries the same offer, and gives a second direction a separate Work ID", async () => {
  const keys: string[] = [];
  const fetch = vi.fn<typeof window.fetch>(async (url, options) => {
    const body = JSON.parse(String(options?.body));
    if (url === endpoint + "/preview") {
      expect(body).toEqual({ ...direction, title: body.title });
      return Response.json({ draft: { ...body, question, claim_id: claim } });
    }
    expect(url).toBe(endpoint);
    expect(body).toEqual({ direction: { ...direction, title: body.direction.title } });
    const id = new Headers(options?.headers).get("Idempotency-Key")!;
    expect(id).toMatch(/^[0-9a-f-]{36}$/u);
    keys.push(id);
    if (keys.length === 1) throw new TypeError("Response lost");
    return Response.json({ issue: { id } }, { status: 201 });
  });
  vi.stubGlobal("fetch", fetch);
  start();
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(question);
  expect(keys).toEqual([]);
  fireEvent.click(byButton(labels.edit));
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(question);
  fireEvent.click(byButton(labels.offer));
  await screen.findByText(labels.errors.failed);
  fireEvent.click(byButton(labels.retry));
  await screen.findByText("Work issue recorded · " + keys[0]);
  expect(screen.getByRole("link", { name: "Open Work issue " + keys[0] }).getAttribute("href")).toBe(
    "#agent-work/research-issues/offer/" + keys[0],
  );
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBe(keys[1]);
  fireEvent.click(byButton(labels.another));
  populate("Check a second assumption");
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(question);
  fireEvent.click(byButton(labels.offer));
  await waitFor(() => expect(screen.getByRole("status").textContent).toContain(keys[2]));
  expect(keys[2]).not.toBe(keys[0]);
});

it.each(["preview", "offer"])("requires reloading the exact note on a stale %s", async (phase) => {
  const fetch = vi.fn<typeof window.fetch>(async (url) => {
    if (phase === "offer" && url === endpoint + "/preview") {
      return Response.json({ draft: { ...direction, question } });
    }
    return Response.json({ error: { code: "research_issue.stale" } }, { status: 409 });
  });
  vi.stubGlobal("fetch", fetch);
  const reload = vi.fn();
  start(reload);
  fireEvent.click(byButton(labels.preview));
  if (phase === "offer") {
    await screen.findByText(question);
    fireEvent.click(byButton(labels.offer));
  }
  await screen.findByText(labels.errors.reload);
  expect(screen.queryByRole("button", { name: labels.offer })).toBeNull();
  fireEvent.click(byButton(labels.reload));
  expect(reload).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledTimes(phase === "offer" ? 2 : 1);
});

it("recovers a lost receipt only from an authorized exact match, after rotating the session and editing the note", async () => {
  const wsB = "88888888-8888-4888-8888-888888888888";
  let issueId = "";
  let posts = 0;
  let reads = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof window.fetch>(async (url, init) => {
      expect([endpoint, endpoint + "/preview"]).toContain(url);
      if (url === endpoint + "/preview") return Response.json({ draft: { ...direction, question } });
      const headers = new Headers(init?.headers);
      if (init?.method === "POST") {
        posts++;
        issueId = headers.get("Idempotency-Key")!;
        throw new TypeError("Lost receipt");
      }
      expect(init?.method).toBe("GET");
      expect(headers.get("X-RM-Session")).toBe("rotated");
      expect(init?.body).toBeUndefined();
      reads++;
      if (reads === 1) return Response.json({ error: { code: "request.forbidden" } }, { status: 403 });
      return Response.json({ items: [{ id: reads === 2 ? wsB : issueId }] });
    }),
  );

  const view = start();
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(question);
  fireEvent.click(byButton(labels.offer));
  await screen.findByText(labels.errors.failed);
  const key = "trellin-pending-offers-" + workspace;
  expect(window.sessionStorage.length).toBe(1);
  const [marker] = JSON.parse(window.sessionStorage.getItem(key)!);
  expect(marker).toEqual({ id: issueId, expires: expect.any(Number) });
  expect(marker.expires).toBeLessThanOrEqual(Date.now() + 24 * 60 * 60 * 1000);
  view.unmount();

  const other = render(<OfferRecovery session="rotated" workspace={wsB} />);
  expect(screen.queryByRole("button", { name: labels.recovery.check })).toBeNull();
  expect(reads).toBe(0);
  other.unmount();

  render(
    <>
      <OfferRecovery session="rotated" workspace={workspace} />
      <ProofNoteOffer
        session="rotated"
        workspace={workspace}
        note={{ ...note, draft_revision: wsB }}
        onReload={vi.fn()}
      />
    </>,
  );
  expect(reads).toBe(0);
  for (const message of [labels.recovery.unavailable, labels.recovery.missing]) {
    fireEvent.click(byButton(labels.recovery.check));
    await screen.findByText(message);
    expect(window.sessionStorage.getItem(key)).not.toBeNull();
    expect(screen.queryByText("Work issue recorded · " + issueId)).toBeNull();
  }
  fireEvent.click(byButton(labels.recovery.check));
  await screen.findByText("Work issue recorded · " + issueId);
  expect(window.sessionStorage.getItem(key)).toBeNull();
  expect(posts).toBe(1);
});

it("expires old pending IDs in this tab without querying the workspace", () => {
  const key = "trellin-pending-offers-" + workspace;
  window.sessionStorage.setItem(key, JSON.stringify([{ id: claim, expires: Date.now() - 1 }]));
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<OfferRecovery session="fixture" workspace={workspace} />);
  expect(screen.queryByRole("button", { name: labels.recovery.check })).toBeNull();
  expect(window.sessionStorage.getItem(key)).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it("offers a distinct creation action when another receipt is unconfirmed", async () => {
  window.sessionStorage.setItem(
    "trellin-pending-offers-" + workspace,
    JSON.stringify([{ id: claim, expires: Date.now() + 60000 }]),
  );
  const fetch = vi.fn<typeof window.fetch>(async (url) => {
    expect(url).toBe(endpoint + "/preview");
    return Response.json({ draft: { ...direction, question } });
  });
  vi.stubGlobal("fetch", fetch);
  start();
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(labels.recovery.separate);
  expect(byButton(labels.recovery.new).disabled).toBe(false);
  expect(screen.queryByRole("button", { name: labels.offer })).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it.each(["preview", "offer"])("reloads the note when its source becomes unavailable during %s", async (phase) => {
  const fetch = vi.fn<typeof window.fetch>(async (url) => {
    if (phase === "offer" && url === endpoint + "/preview") return Response.json({ draft: { ...direction, question } });
    return Response.json({ error: { code: "research_issue.source_unavailable" } }, { status: 503 });
  });
  vi.stubGlobal("fetch", fetch);
  const reload = vi.fn();
  start(reload);
  fireEvent.click(byButton(labels.preview));
  if (phase === "offer") {
    await screen.findByText(question);
    fireEvent.click(byButton(labels.offer));
  }
  await screen.findByText(labels.errors.reload);
  expect(screen.queryByRole("button", { name: labels.retry })).toBeNull();
  fireEvent.click(byButton(labels.reload));
  expect(reload).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledTimes(phase === "offer" ? 2 : 1);
});

it("keeps earlier confirmed Work links when further receipt checks recover other issues", async () => {
  const ids = [claim, note.draft_revision];
  const key = "trellin-pending-offers-" + workspace;
  window.sessionStorage.setItem(key, JSON.stringify(ids.map((id) => ({ id, expires: Date.now() + 60_000 }))));
  const fetch = vi
    .fn<typeof window.fetch>()
    .mockResolvedValueOnce(Response.json({ items: [{ id: ids[0] }] }))
    .mockResolvedValueOnce(Response.json({ items: [] }))
    .mockResolvedValueOnce(Response.json({ items: [{ id: ids[1] }] }));
  vi.stubGlobal("fetch", fetch);
  render(<OfferRecovery session="fixture" workspace={workspace} />);
  fireEvent.click(byButton(labels.recovery.check));
  const first = await screen.findByRole("link", { name: "Open Work issue " + ids[0] });
  expect(first.getAttribute("href")).toBe("#agent-work/research-issues/offer/" + ids[0]);
  expect(JSON.parse(window.sessionStorage.getItem(key)!).map((row: { id: string }) => row.id)).toEqual([ids[1]]);
  fireEvent.click(byButton(labels.recovery.check));
  await screen.findByText(labels.recovery.missing);
  expect(first.isConnected).toBe(true);
  fireEvent.click(byButton(labels.recovery.check));
  const second = await screen.findByRole("link", { name: "Open Work issue " + ids[1] });
  expect(second.getAttribute("href")).toBe("#agent-work/research-issues/offer/" + ids[1]);
  expect(first.isConnected).toBe(true);
  expect(window.sessionStorage.getItem(key)).toBeNull();
});
