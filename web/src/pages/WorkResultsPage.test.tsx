import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import {
  DELIVERY_PREVIEW,
  LEAN_TYPE,
  OFFER,
  PIN,
  PROPOSAL_DIGEST,
  REVIEWED_DELIVERY,
  RUN,
  SEARCH_SCOPE,
  SCOPE_PREMISE,
  SCOPE_PREVIEW,
  TARGET_LINK,
  WORKSPACE,
  decidedPreview,
  placedDelivery,
  recordedPlacement,
  resultReviewMetadata,
} from "../../e2e/work-results-fixture";
import type {
  DeliveryPlacementReceipt,
  DeliveryPreview,
  DeliveryResult,
  EvidenceDetail,
  EvidenceReceipt,
  PremisePreview,
} from "../api/workResults";
import i18n from "../i18n";
import en from "../i18n/en.json";
import zhCN from "../i18n/zh-CN.json";
import { researchIssueHref } from "../shell/route";
import { clearResultsReturn, openTaskFromResults } from "../shell/resultsReturn";
import { CanvasWorkResults, WorkResultsPage } from "./WorkResultsPage";

const CLAIM = "20000000-0000-4000-8000-000000000001";
const EVIDENCE = "20000000-0000-4000-8000-000000000002";
const CHECK = "20000000-0000-4000-8000-000000000003";
const DATE = "2026-11-01T12:10:01Z";
const DIGEST = "a".repeat(64);
const labels = en.workResults;

const receipt: EvidenceReceipt = {
  evidence_id: EVIDENCE,
  claim_id: CLAIM,
  contract_sha256: DIGEST,
  issuance_sha256: DIGEST,
  issued_at: DATE,
  kind: "lean",
  verdict: "verified",
  diff_status: "exact",
  review_status: "approved",
  needs_recheck: true,
  artifact_sha256: DIGEST,
  attempt_id: null,
  audit_attempt_id: null,
  verification_attempt_id: null,
  verifier_name: "Fixture checker",
  verifier_version: "1",
  lean_check_id: CHECK,
  review_id: null,
  reviewed_by: null,
  reviewed_at: null,
  placement: { status: "historical", reason: "superseded", node_id: null },
};

const details: EvidenceDetail = {
  available: true,
  receipt,
  frozen_scope: {
    title: "Historical fixture",
    statement: "Every proposition implies itself.",
    effective_status: "superseded",
    hypotheses: [],
    conclusion: null,
  },
  check: {
    id: CHECK,
    sha256: DIGEST,
    statement_id: CLAIM,
    statement_sha256: DIGEST,
    statement_version: 1,
    target: "goal",
    recorded_at: DATE,
    actual_type: LEAN_TYPE,
    statement_type: LEAN_TYPE,
  },
  ...resultReviewMetadata(EVIDENCE, DATE),
};

async function openEvidence(detail: EvidenceDetail) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init: RequestInit) => {
      expect(init.method).toBe("GET");
      const url = new URL(path, "https://fixture.example");
      if (url.pathname.endsWith("/detail")) {
        expect(url.searchParams.get("evidence")).toBe(EVIDENCE);
        return Response.json(detail);
      }
      expect(url.pathname).toBe("/api/work-results/evidence");
      return Response.json({
        available: true,
        items: [receipt],
        counts: { historical: 1 },
        page: { limit: 25, has_more: false, next_cursor: null },
      });
    }),
  );
  const query = new QueryClient();
  render(
    <QueryClientProvider client={query}>
      <WorkResultsPage session="fixture" sub="results/evidence" />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /Lean evidence.*Historical/ }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps a historical checked type, unrecorded fidelity, and scoped literature reviews distinct", async () => {
  await openEvidence(details);

  const machine = within(screen.getByRole("region", { name: labels.machineVerification }));
  expect(await machine.findByText(LEAN_TYPE)).toBeTruthy();
  expect(machine.getByText(en.status.verified)).toBeTruthy();
  expect(machine.getByText(labels.evidenceStatus.exact)).toBeTruthy();
  expect(machine.getByRole("status").textContent).toBe(labels.reasons.evidence_needs_recheck);

  const fidelity = within(screen.getByRole("region", { name: labels.sourceFidelity.title }));
  expect(fidelity.getByText(labels.sourceFidelity.notRecorded)).toBeTruthy();
  expect(fidelity.queryByText(en.status.approved)).toBeNull();

  const literature = within(screen.getByRole("region", { name: labels.literature.title }));
  expect(literature.getByText(labels.literature.scope.evidence)).toBeTruthy();
  expect(literature.getByText(labels.literature.scope.claim)).toBeTruthy();
  expect(literature.getByText(labels.literature.assessment.not_found)).toBeTruthy();
  expect(literature.getByText(labels.literature.status.needs_review)).toBeTruthy();
  expect(literature.getByText(labels.literature.status.superseded)).toBeTruthy();
  expect(literature.getAllByText(SEARCH_SCOPE)).toHaveLength(2);
  expect(literature.getAllByText("Compared fixture source").filter((item) => !item.closest("details"))).toHaveLength(1);
  expect(literature.getByText("Lemma 2")).toBeTruthy();
  expect(literature.getByText(labels.literature.source.withdrawn)).toBeTruthy();
  expect(literature.queryByText("Uncompared fixture source")).toBeNull();
});

it.each([
  [undefined, labels.literature.unavailable],
  [{ available: false, reviews: [], claim_sources: [] }, labels.literature.unavailable],
  [{ available: true, reviews: [], claim_sources: [] }, labels.literature.empty],
] as const)("reports absent or empty literature records without inferring fidelity", async (literature, message) => {
  await openEvidence({
    ...details,
    check: null,
    source_fidelity: undefined,
    literature: literature && { ...literature, reviews: [], claim_sources: [] },
  });
  expect(await screen.findByText(labels.sourceFidelity.unavailable)).toBeTruthy();
  expect(screen.getByText(message)).toBeTruthy();
  expect(screen.queryByText(LEAN_TYPE)).toBeNull();
});

const exactAddress = `results/evidence/${EVIDENCE}`;
const frozenStatement = details.frozen_scope!.statement!;

function openEvidenceAddress(sub: string, response: (session: string | null) => Response) {
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    expect(path).toBe(`/api/work-results/evidence/detail?evidence=${EVIDENCE}`);
    expect(init.method).toBe("GET");
    return response(new Headers(init.headers).get("X-RM-Session"));
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  const tree = (session: string, workspace: string) => (
    <QueryClientProvider client={client}>
      <WorkResultsPage sub={sub} session={session} workspace={workspace} />
    </QueryClientProvider>
  );
  const { rerender } = render(tree("fixture-a", "workspace-a"));
  return { fetch, switchProject: () => rerender(tree("fixture-b", "workspace-b")) };
}

it("opens one historical receipt by ID without reading the result inventory", async () => {
  const { fetch } = openEvidenceAddress(exactAddress, () => Response.json(details));
  expect(await screen.findByText(frozenStatement)).toBeTruthy();
  expect(screen.getByText(labels.placement.historical)).toBeTruthy();
  expect(screen.getByText(labels.reasons.evidence_needs_recheck)).toBeTruthy();
  expect(document.activeElement).toBe(screen.getByRole("region", { name: labels.recordDetail }));
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("rejects a malformed evidence address without reading any record", async () => {
  const { fetch } = openEvidenceAddress(exactAddress + "/extra", () => Response.json(details));
  expect((await screen.findByRole("alert")).textContent).toBe(labels.invalidEvidenceLink);
  expect(fetch).not.toHaveBeenCalled();
});

it("rejects a detail response for any other evidence ID", async () => {
  const wrongId = "20000000-0000-4000-8000-000000000005";
  openEvidenceAddress(exactAddress, () => Response.json({ ...details, receipt: { ...receipt, evidence_id: wrongId } }));
  expect((await screen.findByRole("alert")).textContent).toBe(labels.errors["results.evidence_link_mismatch"]);
  expect(screen.queryByText(frozenStatement)).toBeNull();
});

it.each([
  [403, labels.errors.forbidden],
  [404, labels.errors.missing],
])("hides the old receipt when another project returns HTTP %s", async (status, message) => {
  const { fetch, switchProject } = openEvidenceAddress(exactAddress, (session) =>
    session === "fixture-a" ? Response.json(details) : Response.json({ error: "Fixture denial" }, { status }),
  );
  expect(await screen.findByText(frozenStatement)).toBeTruthy();
  switchProject();
  expect(screen.queryByText(frozenStatement)).toBeNull();
  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(screen.queryByText(LEAN_TYPE)).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(2);
});

type CanvasFixture = {
  another?: typeof REVIEWED_DELIVERY;
  refresh?: (part: "list" | "detail") => Promise<void> | void;
};

function openDeliveryLedger({
  preview,
  post,
  saved = () => undefined,
  scopePreview,
  scopeDecision,
  selected = REVIEWED_DELIVERY,
  detail,
  canvas,
}: {
  preview: (session: string | null) => DeliveryPreview;
  post: (body: Parameters<typeof recordedPlacement>[0]) => Response | Promise<Response>;
  saved?: () => DeliveryPlacementReceipt | undefined;
  scopePreview?: () => PremisePreview;
  selected?: typeof REVIEWED_DELIVERY;
  detail?: typeof REVIEWED_DELIVERY;
  canvas?: CanvasFixture;
  scopeDecision?: (body: {
    run_id: string;
    proposal_sha256: string;
    decision: "revise" | "reject";
    reason: string;
  }) => Response;
}) {
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    const session = new Headers(init.headers).get("X-RM-Session");
    const url = new URL(path, "https://fixture.example");
    const decision = saved();
    const item = decision ? placedDelivery(decision) : selected;
    if (url.pathname.endsWith("/scope-premise-preview")) {
      expect(url.searchParams.get("run")).toBe(RUN);
      return Response.json(scopePreview?.() ?? { available: false });
    }
    if (url.pathname.endsWith("/scope-premise-decision")) return scopeDecision!(JSON.parse(String(init.body)));
    if (url.pathname.endsWith("/graph"))
      return Response.json({ claim: { id: SCOPE_PREMISE.target.claim_id, title: "Sampling theorem" } });
    if (url.pathname.endsWith("/delivery-placement-decision")) {
      expect(init.method).toBe("POST");
      return post(JSON.parse(String(init.body)));
    }
    expect(init.method).toBe("GET");
    if (url.pathname.endsWith("/delivery-placement-preview")) {
      expect(url.searchParams.get("run")).toBe(RUN);
      return Response.json(preview(session));
    }
    if (url.pathname.endsWith("/detail")) {
      if (decision) await canvas?.refresh?.("detail");
      const other = canvas?.another;
      const record = other && url.searchParams.get("task") === other.task_id ? other : (detail ?? item);
      return Response.json({ available: true, original_available: true, item: record });
    }
    expect(url.pathname).toBe(canvas ? "/api/project-canvas/work-results" : "/api/work-results");
    if (decision) await canvas?.refresh?.("list");
    const items = canvas?.another ? [item, canvas.another] : [item];
    const counts: Record<string, number> = {};
    for (const { placement } of items) counts[placement.status] = (counts[placement.status] ?? 0) + 1;
    return Response.json({
      available: true,
      items,
      counts,
      page: { limit: 25, has_more: false, next_cursor: null },
    });
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  const view = (session: string, workspace: string) => (
    <QueryClientProvider client={client}>
      {canvas ? (
        <CanvasWorkResults
          session={session}
          workspace={workspace}
          onLocate={vi.fn()}
          claimTitle={() => "Synthetic claim"}
        />
      ) : (
        <WorkResultsPage session={session} workspace={workspace} sub="results" />
      )}
    </QueryClientProvider>
  );
  const { rerender } = render(view("first-session", WORKSPACE));
  return { fetch, switchProject: () => rerender(view("second-session", "other-workspace")) };
}

it.each([
  ["en", en],
  ["zh-CN", zhCN],
] as const)(
  "keeps review status and missing formal evidence scoped to each delivery in %s",
  async (language, catalog) => {
    const originalLanguage = i18n.language;
    await i18n.changeLanguage(language);

    const pending: DeliveryResult = {
      ...REVIEWED_DELIVERY,
      title: "Current fixture draft",
      status: "delivered",
      review: null,
      squad: undefined,
    };
    const accepted: DeliveryResult = {
      ...pending,
      task_id: "20000000-0000-4000-8000-000000000010",
      title: "Accepted fixture draft",
      status: "accepted",
      delivery_sha256: "b".repeat(64),
      review: { id: CHECK, delivery_sha256: "b".repeat(64), decision: "accept", reviewed_at: DATE },
    };
    const historical: DeliveryResult = {
      ...pending,
      task_id: "20000000-0000-4000-8000-000000000011",
      title: "Archived fixture draft",
      archived_workspace_id: CLAIM,
      placement: { status: "historical", reason: "archived_delivery" },
    };
    const limited: DeliveryResult = {
      ...pending,
      task_id: "20000000-0000-4000-8000-000000000012",
      title: "Fixture delivery with limited context",
    };
    const items = [pending, accepted, historical, limited];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string, init: RequestInit) => {
        expect(init.method).toBe("GET");
        const url = new URL(path, "https://fixture.example");
        if (url.pathname === "/api/work-results/detail") {
          const item = items.find(({ task_id }) => task_id === url.searchParams.get("task"));
          expect(item).toBeDefined();
          return Response.json({
            available: true,
            original_available: item !== historical,
            item,
            ...(item === pending && { awaiting_human_review: true }),
          });
        }
        expect(url.pathname).toBe("/api/work-results");
        return Response.json({
          available: true,
          items,
          counts: { unplaced: 3, historical: 1 },
          page: { limit: 25, has_more: false, next_cursor: null },
        });
      }),
    );

    try {
      render(
        <QueryClientProvider client={new QueryClient()}>
          <WorkResultsPage session="fixture" workspace={WORKSPACE} sub="results" />
        </QueryClientProvider>,
      );
      const status = catalog.agentWork.status;
      for (const [item, expected] of [
        [pending, status.delivered],
        [accepted, status.accepted],
        [historical, status.deliveryRecorded],
        [limited, status.deliveryRecorded],
      ] as const) {
        fireEvent.click(await screen.findByRole("button", { name: new RegExp(item.title) }));
        const detail = within(screen.getByRole("region", { name: catalog.workResults.recordDetail }));
        const machine = within(await detail.findByRole("region", { name: catalog.workResults.machineVerification }));
        expect(machine.getByText(catalog.workResults.verificationUnrecorded)).toBeTruthy();
        expect(detail.getByText(catalog.workResults.fields.taskStatus).nextElementSibling?.textContent).toBe(expected);
        expect(detail.queryByText(catalog.workResults.fields.reviewDecision)?.nextElementSibling?.textContent).toBe(
          item === accepted ? catalog.agentWork.decision.accept : undefined,
        );
        const original = detail.queryByRole("link", { name: catalog.workResults.openTask });
        if (item === historical) {
          expect(original).toBeNull();
          expect(detail.getByText(catalog.workResults.originalUnavailable)).toBeTruthy();
        } else {
          expect(original?.getAttribute("href")).toBe(`#agent-work/${item.task_id}`);
        }
      }
    } finally {
      cleanup();
      await i18n.changeLanguage(originalLanguage);
    }
  },
);

async function previewDelivery() {
  fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft/ }));
  fireEvent.click(await screen.findByRole("button", { name: labels.previewAction }));
}

it("opens the exact research issue from a verified current delivery", async () => {
  openDeliveryLedger({ preview: () => DELIVERY_PREVIEW, post: vi.fn() });
  fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft/ }));
  const link = await screen.findByRole("link", { name: en.projectCanvas.ideas.viewIssue });
  expect(link.getAttribute("href")).toBe(researchIssueHref(OFFER));
});

it.each([
  { archived_workspace_id: CHECK },
  { placement: { status: "historical", reason: "archived_delivery" } },
  { squad: undefined },
  { squad: { ...REVIEWED_DELIVERY.squad!, offer_id: EVIDENCE } },
  { squad: { ...REVIEWED_DELIVERY.squad!, run_id: CHECK } },
])("withholds the research issue for an archived or unconfirmed origin %j", async (change) => {
  const detail = { ...REVIEWED_DELIVERY, ...change };
  openDeliveryLedger({
    preview: () => DELIVERY_PREVIEW,
    post: vi.fn(),
    selected: detail.archived_workspace_id ? detail : REVIEWED_DELIVERY,
    detail,
  });
  fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft/ }));
  await screen.findByRole("link", { name: labels.openTask });
  expect(screen.queryByRole("link", { name: en.projectCanvas.ideas.viewIssue })).toBeNull();
});

it("shows the exact input and target before explicit attach, retries the same lost decision and rereads it on reopen", async () => {
  let saved: DeliveryPlacementReceipt | undefined;
  const post = vi.fn((action: Parameters<typeof recordedPlacement>[0]) => {
    if (!saved) {
      saved = recordedPlacement(action);
      throw new TypeError("Lost response");
    }
    return Response.json({ decision: saved });
  });
  const { fetch } = openDeliveryLedger({
    preview: () => (saved ? decidedPreview(saved) : DELIVERY_PREVIEW),
    post,
    saved: () => saved,
  });

  await previewDelivery();
  expect(await screen.findByText("1 input version recorded")).toBeTruthy();
  const audit = (await screen.findByText(PIN.sha256)).closest("details")!;
  expect(audit.open).toBe(false);
  expect(within(audit).getByText(PIN.source_id)).toBeTruthy();
  expect(within(audit).getByText(PIN.reference_id)).toBeTruthy();
  expect(screen.getByRole("link", { name: labels.openTarget }).getAttribute("href")).toBe(TARGET_LINK);
  expect(post).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: labels.placementDecision.attach }));
  expect((await screen.findByRole("alert")).textContent).toBe(labels.errors.decisionUnknown);
  expect(screen.queryByRole("button", { name: labels.placementDecision.dismiss })).toBeNull();
  const [request] = post.mock.calls[0]!;
  expect(request).toEqual({
    run_id: RUN,
    action_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
    decision: "attach",
    proposal_sha256: PROPOSAL_DIGEST,
  });
  fireEvent.click(screen.getByRole("button", { name: labels.retry }));
  const receipt = () => screen.findByRole("region", { name: labels.placementDecision.receipt });
  expect(within(await receipt()).getByText(request.action_id)).toBeTruthy();
  expect(post.mock.calls).toEqual([[request], [request]]);
  expect(
    within(await receipt())
      .getByText(PROPOSAL_DIGEST)
      .closest("details")?.open,
  ).toBe(false);

  const previewReads = () => fetch.mock.calls.filter(([path]) => path.includes("/delivery-placement-preview"));
  const readsBeforeReopen = previewReads().length;
  fireEvent.click(screen.getByRole("button", { name: labels.closeDetail }));
  fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft.*Attached/ }));
  expect(within(await receipt()).getByText(request.action_id)).toBeTruthy();
  expect(previewReads().length).toBeGreaterThan(readsBeforeReopen);
  expect(post).toHaveBeenCalledTimes(2);
});

it.each([
  ["research_issue.input_changed", "input_changed"],
  ["agentWork.stale", "proof_note_changed"],
] as const)("requires a fresh preview after %s", async (error, reason) => {
  let stale = false;
  const post = vi.fn(() => {
    stale = true;
    return Response.json({ error }, { status: 409 });
  });
  openDeliveryLedger({
    preview: () =>
      stale
        ? { ...DELIVERY_PREVIEW, placement: { status: "needs_recheck", reason }, proposal: null, proposal_sha256: null }
        : DELIVERY_PREVIEW,
    post,
  });
  await previewDelivery();
  fireEvent.click(await screen.findByRole("button", { name: labels.placementDecision.dismiss }));
  expect((await screen.findByRole("alert")).textContent).toBe(labels.errors[error]);
  expect(screen.queryByRole("button", { name: labels.retry })).toBeNull();
  expect(screen.queryByRole("button", { name: labels.placementDecision.attach })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: labels.previewAction }));
  expect(await screen.findByText(labels.reasons[reason])).toBeTruthy();
  expect(screen.queryByRole("button", { name: labels.placementDecision.dismiss })).toBeNull();
  expect(post).toHaveBeenCalledTimes(1);
});

it("keeps a candidate read-only when its exact signed inputs are unavailable", async () => {
  const post = vi.fn();
  openDeliveryLedger({ preview: () => ({ ...DELIVERY_PREVIEW, candidate_inputs: undefined }), post });
  await previewDelivery();
  expect(await screen.findByText(labels.placementDecision.unavailable)).toBeTruthy();
  expect(screen.queryByRole("button", { name: labels.placementDecision.attach })).toBeNull();
  expect(screen.queryByRole("button", { name: labels.placementDecision.dismiss })).toBeNull();
  expect(post).not.toHaveBeenCalled();
});

it("rejects a changed proof node even when the run and delivery match", async () => {
  const post = vi.fn();
  openDeliveryLedger({
    preview: () => ({
      ...DELIVERY_PREVIEW,
      proposal: {
        ...DELIVERY_PREVIEW.proposal,
        target: { ...DELIVERY_PREVIEW.proposal.target, node_id: "goal:other" },
      },
    }),
    post,
  });
  await previewDelivery();
  expect((await screen.findByRole("alert")).textContent).toBe(labels.errors["results.record_changed"]);
  expect(screen.queryByRole("button", { name: labels.placementDecision.attach })).toBeNull();
  expect(post).not.toHaveBeenCalled();
});

it.each(["results", "canvas"])(
  "does not carry %s decision controls or late receipts into a different Workspace session",
  async (view) => {
    let finish: (value: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => {
      finish = resolve;
    });
    const post = vi.fn<(body: Parameters<typeof recordedPlacement>[0]) => Promise<Response>>(() => pending);
    const { switchProject } = openDeliveryLedger({
      canvas: view === "canvas" ? {} : undefined,
      preview: (session) =>
        session === "first-session" ? DELIVERY_PREVIEW : { ...DELIVERY_PREVIEW, proposal_sha256: null },
      post,
    });
    if (view === "canvas") await filterUnplaced();
    else await previewDelivery();
    fireEvent.click(await screen.findByRole("button", { name: labels.placementDecision.attach }));
    expect(await screen.findByText(labels.placementDecision.recording)).toBeTruthy();
    switchProject();
    await previewDelivery();
    if (view === "canvas")
      expect(screen.getByRole("combobox", { name: labels.disposition })).toHaveProperty("value", "");
    expect(await screen.findByText(labels.placementDecision.unavailable)).toBeTruthy();
    await act(async () => finish(Response.json({ decision: recordedPlacement(post.mock.calls[0]![0]) })));
    expect(screen.queryByRole("region", { name: labels.placementDecision.receipt })).toBeNull();
    expect(screen.queryByRole("button", { name: labels.placementDecision.attach })).toBeNull();
    expect(post).toHaveBeenCalledTimes(1);
  },
);

const anotherDraft = { ...REVIEWED_DELIVERY, task_id: EVIDENCE, title: "Another draft", squad: undefined };

async function filterUnplaced() {
  const filter = await screen.findByRole("combobox", { name: labels.disposition });
  fireEvent.change(filter, { target: { value: "unplaced" } });
  await previewDelivery();
  return filter;
}

function holdResponse() {
  let release!: () => void;
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { pending, release };
}

function openPlacementCanvas(canvas: CanvasFixture, submit?: Promise<void>) {
  let saved: DeliveryPlacementReceipt | undefined;
  const post = vi.fn(async (request: Parameters<typeof recordedPlacement>[0]) => {
    await submit;
    saved = recordedPlacement(request);
    return Response.json({ decision: saved });
  });
  openDeliveryLedger({
    preview: () => (saved ? decidedPreview(saved) : DELIVERY_PREVIEW),
    post,
    saved: () => saved,
    canvas,
  });
  return post;
}

it.each([
  ["attach", "list", "attached"],
  ["dismiss", "detail", "dismissed"],
] as const)(
  "keeps the exact canvas receipt after %s when the %s refresh arrives last (#572)",
  async (action, late, status) => {
    const { pending, release } = holdResponse();
    const post = openPlacementCanvas({ refresh: (part) => (part === late ? pending : undefined) });
    const filter = await filterUnplaced();
    const submit = await screen.findByRole("button", { name: labels.placementDecision[action] });
    submit.focus();
    fireEvent.click(submit);
    const receipt = await screen.findByRole("region", { name: labels.placementDecision.receipt });
    expect(within(receipt).getByText(post.mock.calls[0]![0].action_id)).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(receipt));
    if (late === "list") expect(filter).toHaveProperty("value", "unplaced");
    else await waitFor(() => expect(filter).toHaveProperty("value", ""));
    await act(async () => release());
    const row = await screen.findByRole("button", { name: new RegExp("Reviewed draft.*" + labels.placement[status]) });
    expect(row.getAttribute("aria-pressed")).toBe("true");
    expect(filter).toHaveProperty("value", "");
    expect(screen.queryByText(labels.noPageMatches)).toBeNull();
    expect(screen.getByRole("region", { name: labels.placementDecision.receipt })).toBe(receipt);
    fireEvent.click(screen.getByRole("button", { name: labels.closeDetail }));
    expect(document.activeElement).toBe(row);
    fireEvent.click(row);
    const historical = await screen.findByRole("region", { name: labels.placementDecision.receipt });
    expect(document.activeElement).not.toBe(historical);
    expect(post).toHaveBeenCalledTimes(1);
  },
);

it("keeps a valid canvas filter and the open receipt until the researcher changes the selection (#572)", async () => {
  const post = openPlacementCanvas({ another: anotherDraft });
  const filter = await filterUnplaced();
  fireEvent.click(await screen.findByRole("button", { name: labels.placementDecision.dismiss }));
  await waitFor(() => expect(screen.queryByRole("button", { name: /Reviewed draft/ })).toBeNull());
  expect(filter).toHaveProperty("value", "unplaced");
  const receipt = screen.getByRole("region", { name: labels.placementDecision.receipt });
  expect(within(receipt).getByText(post.mock.calls[0]![0].action_id)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: labels.closeDetail }));
  expect(document.activeElement).toBe(filter);
  fireEvent.click(screen.getByRole("button", { name: /Another draft/ }));
  expect(screen.getByRole("heading", { name: "Another draft" })).toBeTruthy();
  fireEvent.change(filter, { target: { value: "" } });
  expect(screen.queryByRole("region", { name: labels.recordDetail })).toBeNull();
  expect(screen.getByRole("button", { name: /Reviewed draft/ })).toBeTruthy();
  expect(post).toHaveBeenCalledTimes(1);
});

it.each(["list", "detail"])(
  "keeps the recorded receipt if the %s refresh fails and retries only the read (#572)",
  async (failure) => {
    let offline = true;
    const post = openPlacementCanvas({
      refresh: (part) => {
        if (offline && part === failure) throw new TypeError("Read interrupted");
      },
    });
    await filterUnplaced();
    fireEvent.click(await screen.findByRole("button", { name: labels.placementDecision.dismiss }));
    await screen.findByRole("alert");
    const receipt = screen.getByRole("region", { name: labels.placementDecision.receipt });
    expect(within(receipt).getByText(post.mock.calls[0]![0].action_id)).toBeTruthy();
    offline = false;
    fireEvent.click(screen.getByRole("button", { name: labels.retry }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await screen.findByRole("button", { name: /Reviewed draft.*Placement dismissed/ });
    expect(screen.getByRole("region", { name: labels.placementDecision.receipt })).toBe(receipt);
    expect(post).toHaveBeenCalledTimes(1);
  },
);

it("leaves keyboard focus where the researcher moved it during a pending placement (#572)", async () => {
  const { pending, release } = holdResponse();
  const post = openPlacementCanvas({}, pending);
  const filter = await filterUnplaced();
  const submit = await screen.findByRole("button", { name: labels.placementDecision.attach });
  submit.focus();
  fireEvent.click(submit);
  await screen.findByText(labels.placementDecision.recording);
  filter.focus();
  await act(async () => release());
  await screen.findByRole("region", { name: labels.placementDecision.receipt });
  await screen.findByRole("button", { name: /Reviewed draft.*Attached/ });
  expect(document.activeElement).toBe(filter);
  expect(post).toHaveBeenCalledTimes(1);
});

it("never reopens a previous receipt over a later selection when the canvas list refreshes (#572)", async () => {
  const { pending, release } = holdResponse();
  const post = openPlacementCanvas({
    another: anotherDraft,
    refresh: (part) => (part === "list" ? pending : undefined),
  });
  const filter = await filterUnplaced();
  fireEvent.click(await screen.findByRole("button", { name: labels.placementDecision.dismiss }));
  await screen.findByRole("region", { name: labels.placementDecision.receipt });
  fireEvent.change(filter, { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: /Another draft/ }));
  await act(async () => release());
  await screen.findByRole("button", { name: /Reviewed draft.*Placement dismissed/ });
  expect(screen.getByRole("heading", { name: "Another draft" })).toBeTruthy();
  expect(screen.queryByRole("region", { name: labels.placementDecision.receipt })).toBeNull();
  expect(post).toHaveBeenCalledTimes(1);
});

it.each([
  ["active", "attached"],
  ["active", "needs_recheck"],
  ["archived", "historical"],
  [null, "attached"],
])(
  "locates only the current signed claim for the selected canvas delivery (%s, %s)",
  async (claimStatus, placementStatus) => {
    const receipt = recordedPlacement({
      run_id: RUN,
      action_id: RUN,
      decision: "attach",
      proposal_sha256: PROPOSAL_DIGEST,
    });
    const attached = placedDelivery(receipt);
    const recorded = {
      ...attached,
      placement_decision: { ...attached.placement_decision!, target_claim_status: claimStatus },
      formal_verification: "not_recorded",
      adoption: "not_recorded",
      source_fidelity: "needs_recheck",
    };
    const first = { ...REVIEWED_DELIVERY, task_id: EVIDENCE };
    const locate = vi.fn();
    const fetch = vi.fn((path: string, init: RequestInit) => {
      expect(init.method).toBe("GET");
      const url = new URL(path, "https://fixture.example");
      if (url.pathname.endsWith("/scope-premise-preview")) return Response.json({ available: false });
      if (url.pathname.endsWith("/delivery-placement-preview")) {
        expect(url.searchParams.get("run")).toBe(RUN);
        return Response.json({
          ...decidedPreview(receipt),
          placement: { status: placementStatus, reason: "proof_note_changed" },
        });
      }
      if (url.pathname === "/api/work-results/detail") {
        expect(url.searchParams.get("task")).toBe(recorded.task_id);
        return Response.json({ available: true, original_available: true, item: recorded });
      }
      expect(url.pathname).toBe("/api/project-canvas/work-results");
      expect(url.searchParams.get("limit")).toBe("25");
      const more = !url.searchParams.has("cursor");
      if (!more) expect(url.searchParams.get("cursor")).toBe("next");
      return Response.json({
        available: true,
        items: more ? [first] : [recorded],
        counts: { attached: 1, unplaced: 1 },
        page: { limit: 25, has_more: more, next_cursor: more ? "next" : null },
      });
    });
    vi.stubGlobal("fetch", fetch);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CanvasWorkResults
          session="fixture"
          workspace={WORKSPACE}
          onLocate={locate}
          claimTitle={(id) => (id === receipt.claim_id ? "Synthetic claim" : undefined)}
        />
      </QueryClientProvider>,
    );
    fireEvent.change(await screen.findByRole("combobox", { name: labels.disposition }), {
      target: { value: "attached" },
    });
    expect(await screen.findByText(labels.noPageMatches)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: labels.more }));
    fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft.*Attached/ }));
    await screen.findByRole("region", { name: labels.placementDecision.receipt });
    const region = await screen.findByRole("region", { name: labels.recordDetail });
    expect(within(region).getByText(en.squadRun.inputStatus.needs_recheck)).toBeTruthy();
    if (claimStatus === "active" && placementStatus === "attached") {
      fireEvent.click(within(region).getByRole("button", { name: "Locate Synthetic claim on the map" }));
      await waitFor(() => expect(locate).toHaveBeenCalledWith(receipt.claim_id));
    } else {
      expect(within(region).queryByRole("button", { name: /Locate/ })).toBeNull();
    }
    await screen.findByRole("link", { name: labels.openTask });
    await screen.findByRole("region", { name: labels.placementDecision.receipt });
    expect(fetch.mock.calls.filter(([path]) => path.includes("/scope-premise-preview"))).toHaveLength(1);
    expect(fetch).toHaveBeenCalledTimes(claimStatus === "active" && placementStatus === "attached" ? 6 : 5);
  },
);

it.each(["revise", "reject"] as const)(
  "reviews an exact scope premise and records %s only on explicit confirmation",
  async (choice) => {
    const reason = "Reviewed the finite-sample scope.";
    const revised = CHECK;
    const submit = vi.fn((request) =>
      Response.json({
        decision: {
          condition_id: EVIDENCE,
          condition_sha256: DIGEST,
          proposal_sha256: PROPOSAL_DIGEST,
          decision: choice,
          reason: request.reason,
          basis: SCOPE_PREMISE,
          ...(choice === "revise" && {
            revised_claim_id: revised,
            version_id: EVIDENCE,
            relation: { kind: "scope", source: "item:" + EVIDENCE, target: "goal:" + revised },
          }),
        },
      }),
    );
    openDeliveryLedger({
      preview: () => DELIVERY_PREVIEW,
      post: vi.fn(),
      scopePreview: () => SCOPE_PREVIEW,
      scopeDecision: submit,
    });
    fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft/ }));
    const panel = within(await screen.findByRole("region", { name: labels.premise.title }));
    expect(await panel.findByRole("link", { name: "Sampling theorem" })).toBeTruthy();
    expect(panel.getByText(SCOPE_PREMISE.statement.wording)).toBeTruthy();
    expect(panel.getByRole("link", { name: labels.premise.reviewSource }).getAttribute("href")).toContain(RUN);
    const action = panel.getByRole("button", {
      name: choice === "revise" ? labels.premise.revise : labels.premise.dismiss,
    }) as HTMLButtonElement;
    expect(action.disabled).toBe(true);
    fireEvent.change(panel.getByRole("textbox", { name: labels.premise.reason }), { target: { value: reason } });
    expect(submit).not.toHaveBeenCalled();
    fireEvent.click(action);
    expect(
      await panel.findByText(choice === "revise" ? labels.premise.revised : labels.premise.dismissed),
    ).toBeTruthy();
    expect(submit.mock.calls).toEqual([[{ run_id: RUN, proposal_sha256: PROPOSAL_DIGEST, decision: choice, reason }]]);
    expect(panel.queryByRole("button", { name: labels.premise.revise })).toBeNull();
  },
);
it("withholds scope decisions when the accepting review belongs to another generation", async () => {
  const submit = vi.fn();
  openDeliveryLedger({
    preview: () => DELIVERY_PREVIEW,
    post: vi.fn(),
    scopeDecision: submit,
    scopePreview: () => ({
      ...SCOPE_PREVIEW,
      accepting_review: { ...SCOPE_PREVIEW.accepting_review, generation: 7 },
    }),
  });
  fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft/ }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.queryByRole("button", { name: labels.premise.revise })).toBeNull();
  expect(submit).not.toHaveBeenCalled();
});

it("reopens an archived hypothesis decision without exposing a write", async () => {
  const archived = CHECK;
  const basis = { ...SCOPE_PREMISE, basis: { ...SCOPE_PREMISE.basis, workspace_id: archived } };
  const decision = {
    decision: "reject" as const,
    reason: "Preserve the original scope.",
    condition_id: EVIDENCE,
    condition_sha256: DIGEST,
    proposal_sha256: PROPOSAL_DIGEST,
    basis,
  };
  const submit = vi.fn();
  openDeliveryLedger({
    preview: () => DELIVERY_PREVIEW,
    post: vi.fn(),
    scopeDecision: submit,
    selected: { ...REVIEWED_DELIVERY, archived_workspace_id: archived },
    scopePreview: () => ({
      ...SCOPE_PREVIEW,
      run: { ...SCOPE_PREVIEW.run, archived_workspace_id: archived },
      proposal: null,
      proposal_sha256: null,
      decision,
      placement: { status: "historical", reason: "archived_run" },
    }),
  });
  fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft/ }));
  const panel = within(await screen.findByRole("region", { name: labels.premise.title }));
  expect(panel.getByText(labels.reasons.archived_run)).toBeTruthy();
  expect(panel.getByText(decision.reason)).toBeTruthy();
  expect(panel.queryByRole("textbox")).toBeNull();
  expect(submit).not.toHaveBeenCalled();
});
it("refreshes a changed scope after a rejected decision without resubmitting", async () => {
  let changed = false;
  const submit = vi.fn(() => {
    changed = true;
    return Response.json({ error: "research_issue.input_changed" }, { status: 409 });
  });
  openDeliveryLedger({
    preview: () => DELIVERY_PREVIEW,
    post: vi.fn(),
    scopeDecision: submit,
    scopePreview: () =>
      changed
        ? {
            ...SCOPE_PREVIEW,
            proposal: null,
            proposal_sha256: null,
            placement: { status: "needs_recheck", reason: "input_changed" },
          }
        : SCOPE_PREVIEW,
  });
  fireEvent.click(await screen.findByRole("button", { name: /Reviewed draft/ }));
  const panel = within(await screen.findByRole("region", { name: labels.premise.title }));
  await panel.findByRole("link", { name: "Sampling theorem" });
  fireEvent.change(panel.getByRole("textbox"), { target: { value: "Bound the domain." } });
  fireEvent.click(panel.getByRole("button", { name: labels.premise.revise }));
  expect(await panel.findByRole("alert")).toBeTruthy();
  fireEvent.click(panel.getByRole("button", { name: labels.retry }));
  expect(await panel.findByText(labels.reasons.input_changed)).toBeTruthy();
  expect(panel.queryByRole("button", { name: labels.premise.revise })).toBeNull();
  expect(submit).toHaveBeenCalledTimes(1);
});

it.each([
  [true, CHECK, 2, null],
  [false, CHECK, 2, labels.originalUnavailable],
  [undefined, CHECK, 2, labels.originalUnverified],
  [undefined, undefined, 2, labels.originalUnverified],
  [true, CHECK, 3, "mismatch"],
  [true, EVIDENCE, 2, "mismatch"],
] as const)(
  "shows the archived receipt and gates the task link on original verification (%s)",
  async (available, origin, generation, message) => {
    const item = {
      ...REVIEWED_DELIVERY,
      archived_workspace_id: CHECK,
      squad: undefined,
      placement: { status: "historical", reason: "archived_delivery" },
      review: {
        id: EVIDENCE,
        decision: "accept",
        delivery_sha256: REVIEWED_DELIVERY.delivery_sha256,
        reviewed_at: DATE,
      },
    };
    const fetch = vi.fn((path: string, init: RequestInit) => {
      expect(init.method).toBe("GET");
      if (path.endsWith("/detail?task=" + item.task_id))
        return Response.json({
          available: true,
          item: { ...item, archived_workspace_id: origin, generation },
          original_available: available,
          ...(message === "mismatch" && { awaiting_human_review: true }),
        });
      expect(path).toMatch(/^\/api\/work-results\?limit=/);
      return Response.json({
        available: true,
        items: [item],
        counts: { historical: 1 },
        page: { limit: 25, has_more: false, next_cursor: null },
      });
    });
    vi.stubGlobal("fetch", fetch);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <WorkResultsPage session="fixture" workspace={WORKSPACE} sub="results" />
      </QueryClientProvider>,
    );
    const row = await screen.findByRole("button", { name: /Reviewed draft.*Historical/ });
    expect(fetch).toHaveBeenCalledTimes(1);
    fireEvent.click(row);
    const region = within(await screen.findByRole("region", { name: labels.recordDetail }));
    if (message === "mismatch") {
      expect(await region.findByRole("alert")).toBeTruthy();
      expect(region.queryByRole("link", { name: labels.openTask })).toBeNull();
      expect(region.queryByText(en.agentWork.status.delivered)).toBeNull();
      expect(region.queryByText(labels.verificationUnrecorded)).toBeNull();
      return;
    }
    await region.findByText(labels.fields.reviewDecision);
    expect(region.getByText(labels.fields.reviewDecision).nextElementSibling?.textContent).toBe(
      en.agentWork.decision.accept,
    );
    expect(region.getByText(labels.fields.taskStatus).nextElementSibling?.textContent).toBe(
      en.agentWork.status.accepted,
    );
    expect(region.getByText(labels.reasons.archived_delivery)).toBeTruthy();
    expect(region.getByText(CHECK)).toBeTruthy();
    if (message) {
      expect(region.getByText(message)).toBeTruthy();
      expect(region.queryByRole("link", { name: labels.openTask })).toBeNull();
    } else {
      expect(region.getByRole("link", { name: labels.openTask }).getAttribute("href")).toBe(
        "#agent-work/" + item.task_id,
      );
    }
    expect(fetch).toHaveBeenCalledTimes(2);
  },
);

it("restores the exact version on a second page and explains unavailable or cross-project returns without substituting another version", async () => {
  const olderDigest = "8".repeat(64);
  const newer: DeliveryResult = {
    ...REVIEWED_DELIVERY,
    generation: 2,
    delivery_sha256: DIGEST,
    placement: { status: "unplaced", reason: "claim_binding_unavailable" },
  };
  const earlier: DeliveryResult = {
    ...REVIEWED_DELIVERY,
    generation: 1,
    delivery_sha256: olderDigest,
    placement: { status: "historical", reason: "superseded_by_rework" },
  };
  let includeNewer = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      const url = new URL(path, "https://fixture.example");
      if (url.pathname.endsWith("/detail")) {
        return Response.json({ available: true, original_available: true, item: newer });
      }
      if (url.pathname.endsWith("/scope-premise-preview") || url.pathname.endsWith("/delivery-placement-preview")) {
        return Response.json({ available: false });
      }
      if (url.searchParams.has("cursor")) {
        return Response.json({
          available: true,
          items: includeNewer ? [newer] : [],
          counts: includeNewer ? { historical: 1, unplaced: 1 } : { historical: 1 },
          page: { limit: 25, has_more: false, next_cursor: null },
        });
      }
      return Response.json({
        available: true,
        items: [earlier],
        counts: includeNewer ? { historical: 1, unplaced: 1 } : { historical: 1 },
        page: { limit: 25, has_more: includeNewer, next_cursor: includeNewer ? "page-2" : null },
      });
    }),
  );

  // 1. Open page 2, select generation 2 (exact version of same task), leave via Open Agent task, and remount on return.
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const firstRender = render(
    <QueryClientProvider client={client}>
      <WorkResultsPage session="fixture" workspace={WORKSPACE} sub="results" />
    </QueryClientProvider>,
  );
  await screen.findByRole("button", { name: /Reviewed draft.*Historical/ });
  fireEvent.click(screen.getByRole("button", { name: labels.more }));
  const newerRow = await screen.findByRole("button", { name: /Reviewed draft.*Unplaced/ });
  fireEvent.click(newerRow);
  const detail = await screen.findByRole("region", { name: labels.recordDetail });
  const openLink = await within(detail).findByRole("link", { name: labels.openTask });
  window.history.replaceState(null, "", "#agent-work/results");
  fireEvent.click(openLink);
  expect(window.location.hash).toBe(`#agent-work/${REVIEWED_DELIVERY.task_id}`);
  firstRender.unmount();

  // Simulate returning to the saved history entry for Results.
  window.history.replaceState(
    {
      workResultsReturn: {
        session: "fixture",
        workspace: WORKSPACE,
        view: "deliveries",
        selectedKey: `${newer.task_id}/2/${DIGEST}`,
        filter: "",
        scrollTop: 0,
      },
    },
    "",
    "#agent-work/results",
  );
  const returned = render(
    <QueryClientProvider client={client}>
      <WorkResultsPage session="fixture" workspace={WORKSPACE} sub="results" />
    </QueryClientProvider>,
  );
  const restoredNewer = await screen.findByRole("button", { name: /Reviewed draft.*Unplaced/ });
  await waitFor(() => expect(restoredNewer.getAttribute("aria-pressed")).toBe("true"));
  expect(screen.getByRole("button", { name: /Reviewed draft.*Historical/ }).getAttribute("aria-pressed")).toBe("false");
  expect(document.activeElement).toBe(restoredNewer);
  const restoredDetail = screen.getByRole("region", { name: labels.recordDetail });
  expect(within(restoredDetail).getByText(DIGEST)).toBeTruthy();
  // Direct close still returns focus to the restored row.
  fireEvent.click(within(restoredDetail).getByRole("button", { name: labels.closeDetail }));
  expect(document.activeElement).toBe(restoredNewer);
  returned.unmount();

  // 2. When the exact version is unavailable on return, never silently select generation 1.
  includeNewer = false;
  const freshClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  openTaskFromResults(`#agent-work/${newer.task_id}`, newer.task_id, {
    session: "fixture",
    workspace: WORKSPACE,
    view: "deliveries",
    selectedKey: `${newer.task_id}/2/${DIGEST}`,
    filter: "",
    scrollTop: 0,
  });
  window.history.replaceState(
    {
      workResultsReturn: {
        session: "fixture",
        workspace: WORKSPACE,
        view: "deliveries",
        selectedKey: `${newer.task_id}/2/${DIGEST}`,
        filter: "",
        scrollTop: 0,
      },
    },
    "",
    "#agent-work/results",
  );
  const missingRender = render(
    <QueryClientProvider client={freshClient}>
      <WorkResultsPage session="fixture" workspace={WORKSPACE} sub="results" />
    </QueryClientProvider>,
  );
  const unavailableNotice = await screen.findByText(labels.selectionUnavailable);
  await waitFor(() => expect(document.activeElement).toBe(unavailableNotice));
  expect(screen.queryByRole("region", { name: labels.recordDetail })).toBeNull();
  expect(screen.getByRole("button", { name: /Reviewed draft.*Historical/ }).getAttribute("aria-pressed")).toBe("false");
  missingRender.unmount();

  // 3. When the project changes before returning, clear selection and focus the notice.
  const otherWorkspace = "99999999-9999-4999-8999-999999999999";
  window.history.replaceState(
    {
      workResultsReturn: {
        session: "fixture",
        workspace: WORKSPACE,
        view: "deliveries",
        selectedKey: `${newer.task_id}/2/${DIGEST}`,
        filter: "",
        scrollTop: 0,
      },
    },
    "",
    "#agent-work/results",
  );
  const switchedRender = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <WorkResultsPage session="fixture" workspace={otherWorkspace} sub="results" />
    </QueryClientProvider>,
  );
  const changedNotice = await screen.findByText(labels.selectionProjectChanged);
  await waitFor(() => expect(document.activeElement).toBe(changedNotice));
  expect(screen.queryByRole("region", { name: labels.recordDetail })).toBeNull();
  switchedRender.unmount();
  clearResultsReturn();
});
