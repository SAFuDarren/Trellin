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
const sourceEndpoint = "/api/source-observations?view=work-inputs";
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
  await screen.findByText(labels.saved);
  expect(screen.queryByText(keys[0]!)).toBeNull();
  expect(screen.getByRole("link", { name: "Open " + direction.title }).getAttribute("href")).toBe(
    "#agent-work/research-issues/offer/" + keys[0],
  );
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBe(keys[1]);
  fireEvent.click(byButton(labels.another));
  populate("Check a second assumption");
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(question);
  fireEvent.click(byButton(labels.offer));
  const second = await screen.findByRole("link", { name: "Open Check a second assumption" });
  expect(second.getAttribute("href")).toBe("#agent-work/research-issues/offer/" + keys[2]);
  expect(screen.queryByText(keys[2]!)).toBeNull();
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
      expect([endpoint, endpoint + "/preview", endpoint + "/" + issueId]).toContain(url);
      if (url === endpoint + "/preview") return Response.json({ draft: { ...direction, question } });
      const headers = new Headers(init?.headers);
      if (init?.method === "POST") {
        posts++;
        issueId = headers.get("Idempotency-Key")!;
        throw new TypeError("Lost receipt");
      }
      expect(url).toBe(endpoint + "/" + issueId);
      expect(init?.method).toBe("GET");
      expect(headers.get("X-RM-Session")).toBe("rotated");
      expect(init?.body).toBeUndefined();
      reads++;
      if (reads === 1) return Response.json({ error: { code: "request.forbidden" } }, { status: 403 });
      if (reads === 2) return Response.json({ error: { code: "research_issue.not_found" } }, { status: 404 });
      return Response.json({ issue: { id: issueId, direction } });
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
    expect(screen.queryByText(labels.saved)).toBeNull();
  }
  fireEvent.click(byButton(labels.recovery.check));
  await screen.findByText(labels.saved);
  await waitFor(() => expect(window.sessionStorage.getItem(key)).toBeNull());
  expect(posts).toBe(1);
});

function trackedFile(index: number, status = "unchanged", sha256: string | null = "a".repeat(64)) {
  return {
    reference_id: "44444444-4444-4444-8444-" + String(index).padStart(12, "0"),
    path: `notes/check-${index}.md`,
    status,
    sha256,
  };
}

function source(files: ReturnType<typeof trackedFile>[], sourceId = workspace) {
  return Response.json({ source_id: sourceId, revision: note.draft_revision, status: "available", files });
}

const inputPicker = () => screen.getByRole<HTMLSelectElement>("combobox", { name: labels.files.add });
const selectFile = (file: ReturnType<typeof trackedFile>) =>
  fireEvent.change(inputPicker(), { target: { value: file.reference_id } });

it("previews exact digests and retries the same direction, inputs, and key after the source changes", async () => {
  const first = trackedFile(1);
  const second = trackedFile(2, "changed", "b".repeat(64));
  const absent = trackedFile(3, "missing", null);
  let files = [first, second, absent, trackedFile(4, "available"), trackedFile(5, "changed", "invalid")];
  const publications: { id: string; body: unknown }[] = [];
  const fetch = vi.fn<typeof window.fetch>(async (url, options) => {
    if (url === sourceEndpoint) {
      expect(options?.method).toBe("GET");
      expect(options?.body).toBeUndefined();
      return source(files);
    }
    const body = JSON.parse(String(options?.body));
    if (url === endpoint + "/preview") {
      expect(body).toEqual(direction);
      return Response.json({ draft: { ...body, question } });
    }
    expect(url).toBe(endpoint);
    const id = new Headers(options?.headers).get("Idempotency-Key")!;
    publications.push({ id, body });
    if (publications.length === 1) {
      files = [{ ...first, sha256: "c".repeat(64) }, second];
      throw new TypeError("Lost receipt");
    }
    return Response.json({ issue: { id } }, { status: 201 });
  });
  vi.stubGlobal("fetch", fetch);
  start();
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(byButton(labels.files.open));
  await screen.findByRole("option", { name: first.path });
  expect(screen.queryByRole("option", { name: absent.path })).toBeNull();
  expect(screen.queryByRole("option", { name: "notes/check-5.md" })).toBeNull();
  expect(screen.getByRole("option", { name: "notes/check-4.md" })).toBeTruthy();
  selectFile(first);
  selectFile(second);
  expect(screen.queryByRole("option", { name: first.path })).toBeNull();
  fireEvent.click(byButton(labels.preview));
  await screen.findByRole("heading", { name: labels.files.preview });
  expect(screen.getByText(labels.files.fixedVersions)).toBeTruthy();
  const audit = screen.getByText(first.sha256!).closest("details")!;
  expect(audit.open).toBe(false);
  expect(audit.contains(screen.getByText(second.sha256!))).toBe(true);
  expect(publications).toHaveLength(0);
  fireEvent.click(byButton(labels.offer));
  await screen.findByText(labels.errors.failed);
  const pending = JSON.parse(window.sessionStorage.getItem("trellin-pending-offers-" + workspace)!);
  expect(pending).toEqual([{ id: publications[0]?.id, expires: expect.any(Number) }]);
  expect(screen.getByText(first.sha256!)).toBeTruthy();
  const reads = fetch.mock.calls.filter(([url]) => url === sourceEndpoint).length;
  fireEvent.click(byButton(labels.retry));
  await screen.findByRole("link", { name: "Open " + direction.title });
  expect(publications).toHaveLength(2);
  expect(publications[1]).toEqual(publications[0]);
  expect(publications[0]?.body).toEqual({
    direction,
    inputs: [first, second].map(({ reference_id, sha256 }) => ({ reference_id, sha256 })),
  });
  expect(fetch.mock.calls.filter(([url]) => url === sourceEndpoint)).toHaveLength(reads);
});

it.each([
  ["research_issue.input_changed", 409, labels.errors.inputChanged],
  ["research_issue.input_unavailable", 503, labels.errors.inputUnavailable],
  ["request.forbidden", 403, labels.errors.denied],
] as const)("requires explicit reselection after a known %s publication failure", async (code, status, message) => {
  const first = trackedFile(1);
  const replacement = { ...first, sha256: "c".repeat(64), status: "changed" };
  const publications: { id: string; body: { inputs: { reference_id: string; sha256: string }[] } }[] = [];
  const fetch = vi.fn<typeof window.fetch>(async (url, options) => {
    if (url === sourceEndpoint) return source(publications.length ? [replacement] : [first]);
    const body = JSON.parse(String(options?.body));
    if (url === endpoint + "/preview") return Response.json({ draft: { ...body, question } });
    const id = new Headers(options?.headers).get("Idempotency-Key")!;
    publications.push({ id, body });
    if (publications.length === 1) return Response.json({ error: { code } }, { status });
    return Response.json({ issue: { id } }, { status: 201 });
  });
  vi.stubGlobal("fetch", fetch);
  const reload = vi.fn();
  start(reload);
  fireEvent.click(byButton(labels.files.open));
  await screen.findByRole("option", { name: first.path });
  selectFile(first);
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(first.sha256!);
  fireEvent.click(byButton(labels.offer));
  await screen.findByText(message);
  expect(screen.queryByRole("button", { name: labels.retry })).toBeNull();
  expect(screen.queryByRole("button", { name: labels.offer })).toBeNull();
  expect(screen.queryByRole("button", { name: labels.reload })).toBeNull();
  expect(window.sessionStorage.getItem("trellin-pending-offers-" + workspace)).toBeNull();

  fireEvent.click(byButton(labels.files.reselect));
  await screen.findByRole("option", { name: replacement.path });
  expect(inputPicker().value).toBe("");
  expect(byButton(labels.preview).disabled).toBe(true);
  expect(screen.queryByRole("button", { name: "Remove " + first.path })).toBeNull();
  selectFile(replacement);
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(replacement.sha256!);
  expect(screen.queryByText(first.sha256!)).toBeNull();
  fireEvent.click(byButton(labels.offer));
  await screen.findByRole("link", { name: "Open " + direction.title });
  expect(publications[1]?.id).not.toBe(publications[0]?.id);
  expect(publications[1]?.body.inputs).toEqual([
    { reference_id: replacement.reference_id, sha256: replacement.sha256 },
  ]);
  expect(reload).not.toHaveBeenCalled();
});

it("catches an updated digest before preparing a preview", async () => {
  const file = trackedFile(1);
  let current = file;
  const fetch = vi.fn<typeof window.fetch>(async (url) => {
    expect(url).toBe(sourceEndpoint);
    return source([current]);
  });
  vi.stubGlobal("fetch", fetch);
  start();
  fireEvent.click(byButton(labels.files.open));
  await screen.findByRole("option", { name: file.path });
  selectFile(file);
  current = { ...current, sha256: "d".repeat(64) };
  fireEvent.click(byButton(labels.preview));
  await screen.findByText(labels.errors.inputChanged);
  expect(fetch.mock.calls.every(([url]) => url === sourceEndpoint)).toBe(true);
  expect(screen.queryByRole("button", { name: labels.offer })).toBeNull();
  expect(byButton(labels.files.reselect)).toBeTruthy();
});

it("limits a direction to sixteen files and excludes tracked files belonging to another workspace", async () => {
  const files = Array.from({ length: 17 }, (_, index) => trackedFile(index + 1));
  let sourceId = claim;
  const fetch = vi.fn<typeof window.fetch>(async (url) => {
    expect(url).toBe(sourceEndpoint);
    return source(files, sourceId);
  });
  vi.stubGlobal("fetch", fetch);
  start();
  fireEvent.click(byButton(labels.files.open));
  await screen.findByText(labels.files.unavailable);
  expect(screen.queryByRole("combobox", { name: labels.files.add })).toBeNull();
  sourceId = workspace;
  fireEvent.click(byButton(labels.files.refresh));
  await screen.findByRole("option", { name: files[0]?.path });
  for (const file of files.slice(0, 16)) selectFile(file);
  expect(inputPicker().disabled).toBe(true);
  expect(screen.getByText(labels.files.limit)).toBeTruthy();
  fireEvent.click(byButton("Remove " + files[0]?.path));
  expect(inputPicker().disabled).toBe(false);
  selectFile(files[16]!);
  expect(inputPicker().disabled).toBe(true);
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
    .mockResolvedValueOnce(Response.json({ issue: { id: ids[0], direction: { title: "Check the first case" } } }))
    .mockResolvedValueOnce(Response.json({ error: { code: "research_issue.not_found" } }, { status: 404 }))
    .mockResolvedValueOnce(Response.json({ issue: { id: ids[1], direction: { title: "Compare results" } } }));
  vi.stubGlobal("fetch", fetch);
  render(<OfferRecovery session="fixture" workspace={workspace} />);
  fireEvent.click(byButton(labels.recovery.check));
  const first = await screen.findByRole("link", { name: "Open Check the first case" });
  expect(first.getAttribute("href")).toBe("#agent-work/research-issues/offer/" + ids[0]);
  await waitFor(() =>
    expect(JSON.parse(window.sessionStorage.getItem(key)!).map((row: { id: string }) => row.id)).toEqual([ids[1]]),
  );
  await screen.findByText(labels.recovery.missing);
  expect(first.isConnected).toBe(true);
  fireEvent.click(byButton(labels.recovery.check));
  const second = await screen.findByRole("link", { name: "Open Compare results" });
  expect(second.getAttribute("href")).toBe("#agent-work/research-issues/offer/" + ids[1]);
  expect(first.isConnected).toBe(true);
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    endpoint + "/" + ids[0],
    endpoint + "/" + ids[1],
    endpoint + "/" + ids[1],
  ]);
  await waitFor(() => expect(window.sessionStorage.getItem(key)).toBeNull());
});
