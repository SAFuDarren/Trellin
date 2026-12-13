import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import "../i18n";
import en from "../i18n/en.json";
import type { ProofNotePin, ProofNotePinChange } from "../api/proofNotePins";
import { ProofNotePins } from "./ProofNotePins";

const labels = en.proofNotePins;
const ref = {
  claim_id: "11111111-1111-4111-8111-111111111111",
  node_id: "lean:22222222-2222-4222-8222-222222222222",
  revision: "33333333-3333-4333-8333-333333333333",
};
const pin: ProofNotePin = { ...ref, claim_title: "Fixture claim", node_title: "Fixture step", status: "current" };
const notePath = "/api/proof-note-pins/note?" + new URLSearchParams(ref);

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
});

afterEach(() => vi.unstubAllGlobals());

async function choosePin() {
  fireEvent.click(screen.getByRole("button", { name: labels.browse }));
  fireEvent.change(await screen.findByRole("combobox", { name: labels.search }), { target: { value: "fixture step" } });
  fireEvent.keyDown(screen.getByRole("combobox", { name: labels.search }), { key: "Enter" });
  return within(await screen.findByRole("dialog", { name: labels.note }));
}

it("forgets the open note when its pin disappears and requires a new selection after recovery", async () => {
  const fetch = vi.fn(async () => Response.json({ note: { ...pin, text: "Saved draft" } }));
  vi.stubGlobal("fetch", fetch);
  const layer = (pins: ProofNotePin[]) => (
    <ProofNotePins
      session="session"
      controls={{ snapshot: { available: true, visible: true, pins }, change: vi.fn(), busy: false }}
      onViewNode={vi.fn()}
    />
  );
  const view = render(layer([pin]));
  const dialog = await choosePin();
  expect(await dialog.findByText("Saved draft")).toBeTruthy();
  view.rerender(layer([]));
  expect(screen.queryByRole("dialog")).toBeNull();
  view.rerender(layer([pin]));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
  const reopened = await choosePin();
  expect(await reopened.findByText("Saved draft")).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it.each([409, 404, 200])(
  "keeps a changed or gone pin removable without exposing replacement text (%s)",
  async (status) => {
    const fetch = vi.fn(async () =>
      status === 200
        ? Response.json({ note: { ...pin, revision: "replacement", text: "Text of a different revision" } })
        : Response.json({ error: { code: "proof_note_pin.stale" } }, { status }),
    );
    vi.stubGlobal("fetch", fetch);
    const change = vi.fn<(action: ProofNotePinChange) => Promise<void>>().mockResolvedValue(undefined);
    const onViewNode = vi.fn().mockResolvedValue(undefined);
    render(
      <ProofNotePins
        session="session"
        controls={{ snapshot: { available: true, visible: true, pins: [pin] }, change, busy: false }}
        onViewNode={onViewNode}
      />,
    );
    expect(fetch).not.toHaveBeenCalled();
    const dialog = await choosePin();
    expect(await dialog.findByText(labels.stale)).toBeTruthy();
    expect(fetch).toHaveBeenCalledWith(notePath, expect.objectContaining({ method: "GET" }));
    expect(dialog.queryByText("Text of a different revision")).toBeNull();
    expect(onViewNode).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole("button", { name: labels.remove }));
    expect(change).toHaveBeenCalledWith({ action: "unpin", ...ref });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: labels.note })).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: labels.browse })));
  },
);
