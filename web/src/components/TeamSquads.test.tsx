import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import "../i18n";
import { TeamSquads } from "./TeamSquads";

const template = {
  id: "execute-and-review",
  version: 1,
  max_rework: 1,
  stages: [{ id: "execute", role: "executor", after: "approval" }],
};
const agents = [
  { id: "executor", name: "Methods Agent", connection_id: "model-1" },
  { id: "reviewer", name: "Review Agent", connection_id: "model-2" },
];

function showSquads() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <TeamSquads session="fixture" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.dispatchEvent(new Event("close"));
  };
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("requires a name and two distinct Agents, then rechecks live model availability before saving", async () => {
  let reviewerStatus = "untested";
  const fetch = vi.fn(async (url: string) => {
    if (url === "/api/team-squads") return Response.json({ templates: [template], squads: [] });
    if (url === "/api/team-agents") return Response.json({ agents });
    if (url === "/api/model-connections?scope=squad") {
      return Response.json({
        connections: [
          { id: "model-1", status: "connected", fingerprint: "a".repeat(64) },
          { id: "model-2", status: reviewerStatus, fingerprint: "b".repeat(64) },
        ],
      });
    }
    throw new Error(`Unexpected API request ${url}`);
  });
  vi.stubGlobal("fetch", fetch);
  showSquads();
  await screen.findByText("No Squads saved for this project.");
  fireEvent.click(screen.getByRole("button", { name: "Add Squad" }));
  const dialog = within(screen.getByRole("dialog"));
  await within(dialog.getByRole("combobox", { name: "Reviewer" })).findByRole("option", { name: "Review Agent" });
  const save = dialog.getByRole("button", { name: "Save Squad" });
  const name = dialog.getByLabelText("Squad name");
  const executor = dialog.getByRole("combobox", { name: "Executor" });
  const reviewer = dialog.getByRole("combobox", { name: "Reviewer" });

  fireEvent.click(save);
  expect(dialog.getByRole("alert").textContent).toBe("Enter a Squad name of 1 to 80 printable characters.");
  fireEvent.change(name, { target: { value: "Proof readers" } });
  fireEvent.click(save);
  expect(dialog.getByRole("alert").textContent).toBe("Choose an executor.");
  fireEvent.change(executor, { target: { value: "executor" } });
  fireEvent.click(save);
  expect(dialog.getByRole("alert").textContent).toBe("Choose a reviewer.");
  fireEvent.change(reviewer, { target: { value: "executor" } });
  expect(dialog.getByRole("alert").textContent).toBe("Choose different Agents for executor and reviewer.");
  fireEvent.change(reviewer, { target: { value: "reviewer" } });

  reviewerStatus = "not_installed";
  fireEvent.click(save);
  await dialog.findByText(/The reviewer's model connection is unavailable/);
  expect((name as HTMLInputElement).value).toBe("Proof readers");
  expect((reviewer as HTMLSelectElement).value).toBe("reviewer");
  expect(reviewer.getAttribute("aria-invalid")).toBe("true");
  expect(fetch.mock.calls.filter(([url]) => url === "/api/model-connections?scope=squad")).toHaveLength(2);
  expect(fetch.mock.calls.some(([url]) => url === "/api/team-squads/save")).toBe(false);
});

it("opens existing bindings and reports a refusal without clearing the draft", async () => {
  const squad = {
    id: "squad",
    name: "Proof readers",
    revision: 3,
    template_id: template.id,
    template_version: template.version,
    executor_id: "executor",
    reviewer_id: "reviewer",
  };
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    if (url === "/api/team-squads") return Response.json({ templates: [template], squads: [squad] });
    if (url === "/api/team-agents") return Response.json({ agents });
    if (url === "/api/model-connections?scope=squad") {
      return Response.json({
        connections: [
          { id: "model-1", status: "connected", fingerprint: "a".repeat(64) },
          { id: "model-2", status: "untested", fingerprint: "b".repeat(64) },
        ],
      });
    }
    if (url === "/api/team-squads/save") {
      expect(init.method).toBe("POST");
      expect(JSON.parse(init.body as string)).toEqual({ ...squad, name: "Updated Squad" });
      return Response.json({ error: "Forbidden" }, { status: 403 });
    }
    throw new Error(`Unexpected API request ${url}`);
  });
  vi.stubGlobal("fetch", fetch);
  showSquads();
  fireEvent.click(await screen.findByRole("button", { name: "Edit Squad Proof readers" }));
  const dialog = within(screen.getByRole("dialog"));
  const name = dialog.getByLabelText("Squad name") as HTMLInputElement;
  const reviewer = dialog.getByLabelText("Reviewer") as HTMLSelectElement;
  await within(reviewer).findByRole("option", { name: "Review Agent" });
  expect(name.value).toBe("Proof readers");
  expect(reviewer.value).toBe("reviewer");
  fireEvent.change(name, { target: { value: "Updated Squad" } });
  fireEvent.click(dialog.getByRole("button", { name: "Save Squad" }));
  await dialog.findByText("This session cannot access Squad settings. Reopen the project from the Trellin launcher.");
  expect(name.value).toBe("Updated Squad");
});
