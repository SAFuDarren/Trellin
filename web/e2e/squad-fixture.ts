import type { Page } from "@playwright/test";
import type { TeamAgent } from "../src/api/teamAgents";
import type { Squad, SquadTemplate } from "../src/api/teamSquads";

const template: SquadTemplate = {
  id: "execute-and-review",
  version: 1,
  max_rework: 1,
  stages: [
    { id: "execute", role: "executor", after: "approval" },
    { id: "review", role: "reviewer", after: "delivery" },
    { id: "rework", role: "executor", after: "return" },
    { id: "review-rework", role: "reviewer", after: "revised_delivery" },
    { id: "report", after: "terminal_outcome" },
  ],
};
const localConnection = "11111111-1111-4111-8111-111111111111";
const reviewConnection = "22222222-2222-4222-8222-222222222222";
const unavailable = "33333333-3333-4333-8333-333333333333";
const connections = [
  { id: localConnection, provider: "ollama-native", status: "untested", fingerprint: "a".repeat(64) },
  { id: reviewConnection, provider: "codex-cli", status: "connected", fingerprint: "b".repeat(64) },
  { id: unavailable, provider: "claude-code", status: "not_installed", fingerprint: null },
];

export const squadAgents: TeamAgent[] = [
  { id: "44444444-4444-4444-8444-444444444444", name: "Methods Agent", connection_id: localConnection },
  { id: "55555555-5555-4555-8555-555555555555", name: "Review Agent", connection_id: reviewConnection },
  { id: "66666666-6666-4666-8666-666666666666", name: "Offline Agent", connection_id: unavailable },
].map((agent) => ({ ...agent, revision: 1, avatar: "book", description: "", instructions: "", starters: [] }));

export const sampleSquad: Squad = {
  id: "77777777-7777-4777-8777-777777777777",
  revision: 1,
  name: "Proof readers",
  template_id: template.id,
  template_version: template.version,
  executor_id: squadAgents[0]!.id,
  reviewer_id: squadAgents[1]!.id,
};

export async function mockSquadReads(page: Page, squads: () => Squad[], agents = squadAgents) {
  await page.route("**/api/team-squads", (route) =>
    route.fulfill({ json: { templates: [template], squads: squads() } }),
  );
  await page.route("**/api/team-agents", (route) => route.fulfill({ json: { agents } }));
  await page.route(/\/api\/model-connections\?scope=squad$/, (route) => route.fulfill({ json: { connections } }));
}
