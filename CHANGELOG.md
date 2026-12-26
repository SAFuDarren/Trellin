# Changes

## 1.0.246

- Refs #6: Add `uv.lock` for reproducible development installs, add `pyrightconfig.json` (basic mode for `research_multiplier`, strict for new kernel plugin protocol), add the shrinking `scripts/ruff-format-baseline.txt` guard (`scripts/check_ruff_format.py`) with offline unit tests, and run the format baseline check in CI.
- Refs #6: Clear the remaining strict-mode diagnostic in `research_multiplier/protocol/verification_plugins.py`, add the shrinking `scripts/pyright-baseline.json` guard (`scripts/check_pyright.py`) with offline unit tests, and run Pyright on Python 3.14 CI.
- Added workspace-scoped `/api/v1/workspaces/{workspace_id}/{inbox,library,progress,team,decision-records}` read routes reusing existing `workbench_sections` snapshot handlers and OpenAPI response schemas, with matching `V1_ERRORS` entries, `X-Request-Id`, structured access logs, and offline contract tests (#11).
- Refs #23: Record baseline-derived latency and delivery thresholds in `scripts/metrics-thresholds.json`, add `scripts/check_metrics_thresholds.py` with offline unit tests, and schedule a non-required weekly/manual workflow (`.github/workflows/metrics.yml`) outside the PR merge path.
- Closes #78: Add reproducible public computation runner/archive/replay (`research_multiplier/domain_packages/reproducible_computation.py`), append-only PostgreSQL migration `0095` (`rm.computation_records` and `rm.computation_record_status` with input/verifier/environment/basis retirement staleness tracking), workflow integration (`research_multiplier/workflows/computation_workflow.py` and `research_multiplier/proof/lean_computation.py`) bridging exact witnesses to registered checkers and native Lean verification, review-surface provenance (`research_review.evidence_packet` and `workbench_results.evidence_detail`), and CHSH offline/PostgreSQL/native-Lean regressions.
- Added append-only conjecture candidate review dispositions (`rm.research_conjecture_reviews`, `rm.research_conjecture_status`, `rm.reject_research_conjecture`, `rm.refine_research_conjecture`) and linked side-result drafts (`rm.research_side_result_drafts`, `rm.research_side_result_status`, `rm.create_side_result_draft`, `rm.list_goal_side_results`) in migration `0097` (#79).
- Added local-first and offline Formalpedia lead retrieval, structured candidate comparison with low-cost discriminating checks via the A3 verification plugin interface (`screen_conjecture`), candidate rejection/refinement without implicit basis changes, linked side-result drafts with stale-basis surfacing, and additive `goal explore`, `goal compare`, `goal reject-conjecture`, `goal refine-conjecture`, `goal side-result`, and `goal side-results` CLI commands.
- Added append-only bottleneck evaluation case intake and review tables (`rm.bottleneck_eval_cases`, `rm.bottleneck_eval_case_reviews`, `rm.bottleneck_eval_case_status`, migration `0096`) with split disjointness, public vs restricted (local-only) workspace sensitivity enforcement, and verification-input retirement staleness tracking (#80).
- Added paired bottleneck shadow evaluation and promotion gating in `research_multiplier.evaluations.bottleneck_shadow` (plus additive `eval bottleneck-capture`, `eval bottleneck-review`, `eval bottleneck-list`, and `eval bottleneck-status` CLI commands) separating provider failures from proof failures, measuring verification wait time separately from model latency, covering proof/refutation/unresolved/multi-route/computation-assisted cases, keeping partially measured runs visible, and reusing `rm.attest_lean_route`, `rm.activate_lean_route`, and `rm.rollback_lean_route`.
- Authorize automatic research-issue dispatch from Workbench and show both assigned Agents, the current stage, and blockers on the board.
- Research ideas on the project map now show whether they are linked to Work. Find hidden or off-screen ideas, remember visibility per researcher on this device and return to the original proof node, related results or linked research issue. Standalone ideas wrap below the results and respect manual placements.

The project map refreshes pinned private notes when claims change. If a pin disappears or the list cannot be refreshed, the map hides the affected markers and closes the open note. When access returns, select a pin to read its saved revision again.
- Create an automation from an editable template or start blank. Review the frozen scope, actions, model permissions and budget before approval. Repeated approval starts no extra run. A busy worker can pick up an approved rule on a later pass. Pause and resume preserve the remaining budget and require database revision `0093`. Removing a rule permanently stops future runs and keeps its history. External model connections still require confirmation in Proof task (#94).
- Reserve non-overlapping space for the compact Global map on narrow stages and persist overview position and width across native Mac app restarts (#154).
- Strip whole checker-added wrapper parentheses when rendering Lean statements across the Inspector, Proof task dialog, Lemma plan, Claim reader, and Library, while keeping meaningful parentheses intact and exposing byte-exact stored text via Show exact text and Copy exact text (#155).
- Trellin now uses consistent English and Chinese names for claims, goals, projects and Agents. The map and search show readable domain names. Authorization previews, activity and errors explain what to check or do next, with exact messages and setup commands available on demand. (#156)
- type: patch
issue: 159
summary: Replace text-only loading messages with layout-stable placeholders, slow-request feedback, and inline retry across Inspector, Proof task dialog, Library table, Claims board, and Conversation thread.
- Refs #165: Derive the Shortcut sheet's link-claim label and shortcut from the shared graph action registry, add unit coverage for shared action definitions, and extend context menu browser checks to verify toolbar parity and `#166` success/error copy toasts.
- type: patch
issue: 166
summary: Add semantic info/success/error tones and live-region roles to ActionFeedback toasts, show a View confirmation toast for recorded theorems, and add safe Retry on failed canvas mutations.
- Make **Add theorem** a compact two-step composer with property chips (record kind menu, optional claim code, destination), `⌘↵`/`Ctrl+Enter` submit, **Add another** keeping the dialog open with chips preserved, explicit step-two confirmation before writing goals, and a compact link to Review instead of listing pending drafts inside the create dialog. Keep **Proof task** available persistently inside the claim inspector while preserving the authorization dialog (`#167`).
- Added shared `web/src/canvas/` module (`camera.ts`, `interaction.ts`, `useCanvasWheel.ts`) with pure camera math, explicit `idle`/`panning`/`dragging`/`linking`/`linkSelected` interaction state machine, and unified non-passive wheel/pinch handling, covered by Vitest unit tests (#223).
- Migrated `GraphView.tsx`, `ProjectCanvas.tsx`, and `CanvasZoom.tsx` to `web/src/canvas/` and `Button unstyled`, removing all remaining `camera` and `wheel` allowances (plus `CanvasZoom` `button` allowances) from `web/scripts/interface-legacy.json`. Documented `web/src/canvas/` in `docs/engineering.md`.
- Upgrade the in-house proof graph layout with virtual dummy routing channels for multi-rank edges, multi-sweep barycentre ordering with adjacent transposition, spread top/bottom card edge ports, and deterministic non-locale/non-status tie-breaking, eliminating edge-node overlaps and bundled ports across the 7- and 55-node fixtures (#224).
- Refs #225: Add root `--z-*` layering tokens preserving existing stacking order, replace all raw `z-index` declarations across the 10 stylesheets, retire all `z-index` entries from `web/scripts/interface-legacy.json`, and enforce `var(--math)` formula-only role usage in `web/stylelint.config.js` (with existing non-formula legacy uses explicitly budgeted so visual baselines stay unchanged).
- Refs #225: Replace 23 exact pixel-identical `font-size` and `border-radius` declarations with shared root tokens across 6 standalone stylesheets (`source-workspace-bar.css`, `learning.css`, `project-canvas.css`, `research-board.css`, `team.css`, `work-panel.css`) and remove their entries from `web/scripts/interface-legacy.json`.
- Refs #225: Declare explicit `@layer tokens, base, components, pages;` cascade order in `web/src/styles/layers.css`, split the 3,088-line `web/src/styles/workbench.css` into 9 layered domain stylesheets (`tokens.css`, `base.css`, `workbench-frame.css`, `workbench-sidebar.css`, `workbench-graph.css`, `workbench-activity.css`, `workbench-review.css`, `workbench-rail.css`, `workbench-pages.css`), update `stylelint.config.js` `tokenSheets`, and relocate `workbench.css` legacy budgets 1:1 (44 -> 44, zero new exceptions).
- Split `AgentWorkPage.tsx` (1,395 → 399 lines) into cohesive modules under `web/src/components/agent-work/` (`shared.tsx`, `AgentWorkMessage.tsx`, `AgentWorkApproval.tsx`, `NewAgentWork.tsx`, `AgentWorkDetail.tsx`) with no behavior or export changes (#226).
- Refs #228: Document 10 core workbench GET endpoints in `workbench.openapi.json`, remove them from `web/scripts/legacy-api-routes.txt`, regenerate `web/src/api/claims.generated.ts`, reuse generated TypeScript types in the API modules, and add offline contract tests validating `workbench_fixture.py` responses with `jsonschema`.
- Refs #228: Document 12 more core workbench GET routes in `workbench.openapi.json`, remove them from `web/scripts/legacy-api-routes.txt` (`121 -> 109`), extend `gen-api.mjs` for open object maps (`Record<string, unknown>`), reuse generated `ActivityRecord`, `GuidanceNote`, and `ActivitySnapshot` types in `web/src/workbench/types.ts`, and expand `tests/offline/test_workbench_openapi_contract.py` to cover 21 fixture-served GET responses plus schema validation for `/api/project-canvas/foundations`.
- Refs #228: Document the remaining 10 named core workbench GET routes (`/api/graph`, `/api/inbox`, `/api/library`, `/api/team`, `/api/progress`, `/api/automation`, `/api/threads`, `/api/role-models`, `/api/decision-records`, `/api/proof-task`), shrink `web/scripts/legacy-api-routes.txt` below 100 (`109 -> 99`), regenerate `claims.generated.ts`, and validate all 31 live fixture GET responses in `tests/offline/test_workbench_openapi_contract.py`.
- Refs #228: Organize private `/api/*` dispatch in `research_multiplier/workbench/routes_api.py` into declarative `GET_ROUTES` and `POST_ROUTES` tables mapping each path to its handler and OpenAPI `operationId`, extend `web/scripts/check_api_routes.py` to enforce table-to-OpenAPI `operationId` parity without importing the app, and add offline unit/contract tests.
- type: patch
issue: 229
summary: Add a shared optimistic mutation helper with rollback, sequence guards, and policy docs, and migrate reversible canvas/idea mutations to it.
- Workbench checks now flag new hard-coded styles, duplicated controls, misplaced canvas gestures and undocumented routes. The pull request template accepts the required task link and asks for evidence for each criterion. Both engineering guides explain how to check interface changes and retire existing exceptions.
- Complete #247 Work view features: saved, named, reordered, and sidebar-pinned views for Claims and Agent work, built-in view hiding in the Work panel, visible column toggles, persisted resizable table column widths, and Agent work search/type/date filters with removable chips (#247).
- Added batch action runner (`web/src/shell/batchActions.ts`), floating batch toolbar actions, and right-click/`Shift+F10` context menu on Claims and Agent tasks (`list`/`table`) with per-item outcome reporting, retry for failed items, and Undo for reversible pin/unpin batches (#248). Added Copy links (`#workbench/claim/<id>` / `#agent-work/<id>`) alongside Copy record IDs; recorded decisions remain unbatched.
- Wired `ClaimsPage` `board`, `list`, and `table` views to the existing `WorkPeek`/`ClaimReader` side preview so opening a claim no longer expands inline or shifts adjacent rows/cards; added `Enter` in `ClaimReader` to open the full claim directly.
- Migrated `WorkItemSelection.tsx`'s two raw `<button>` elements to `Button` and retired its entry from `web/scripts/interface-legacy.json`.
- Added workspace-scoped triage state (`web/src/shell/activityTriage.ts`) on the full Agent activity page (`#agent-work/activity`) with durable read/unread, archive/restore, snooze (1 hour / 1 day) with automatic wake-up when an item's activity state changes or its deadline passes, single-step undo (`Z`), keyboard triage (`E` archive, `H` snooze, `Z` undo), bulk actions (`Mark all read`, `Archive read`, `Archive completed`), and source filters (#249).
- Migrated `WorkspaceActivity.tsx`'s three raw `<button>` elements to `Button unstyled` and removed its entry from `web/scripts/interface-legacy.json`. The compact activity drawer and team agent detail views remain unchanged.
- The map, boards, lists and tables now use the same status symbols. A claim can stay in progress while a separate question mark shows it needs your decision. Agent tasks and proof activity use distinct symbols for running, queued and failed work.
- Work now tells you when part of Needs you is unavailable. You can retry missing sources while keeping other items open. Pending reviews show the claim, declaration and waiting time.
- type: patch
issue: 276
summary: Keep the Settings left navigation aria-current highlight synced with scrolling and search jumps.
- Unified the workbench destination registry (`web/src/shell/spaces.ts`), workspace work-count selector (`web/src/shell/workspaceActivity.ts`), and job/task display descriptions (`web/src/shell/workDescriptions.ts`) across the rail, Help, Command Palette, Claims, Team, and Agent tasks (#282, #269).

- Every destination is defined once with its icon, route, description, and badge source; the Command Palette now includes registered destinations, and "Open in workbench" actions derive their label from the registry (`Open in Project map`).
- Removed the duplicated Model connections block from Team → Runtimes and replaced it with a link to Team → Models.
- Team → Jobs now describes what each job works on (kind and obligation/target), who runs it, and live elapsed duration for running jobs instead of showing the model under "What" and "Not recorded" under "Took".
- Agent tasks' empty state explains active proof runs counted by the shared selector and links directly to Claims and Team → Jobs.
- Added recurrence guards: unit tests for Help/Command Palette destination coverage and fixture count parity, an ESLint rule forbidding raw `href("<section>")` literals and hard-coded destination labels outside the registry, and a PR template checklist question.
- Align Help descriptions and English/Chinese quickstarts with the five-space navigation structure and enforce distinct space/entry labels and Help coverage via unit tests (#289).
- Added current-project Agent tasks and review items to the command palette search (#299).

- Search Agent tasks by title or exact record ID, displaying task title, assigned Agent, and state, opening `#agent-work/<id>` directly.
- Search review items by related claim, declaration, or exact record ID, displaying title/declaration, related claim, and review type, opening the canonical review or squad-run route without dispatching work or recording a decision.
- Reopening from Recent uses the same canonical route and stays scoped to the active project; missing Agent task and review record routes now provide a direct return link.
- Scope Work pins per project, support pinning Agent tasks and claims with status marks and keyboard shortcut (p), keep missing pins removable with a link back to Work, avoid duplicate highlights when a pinned item is also in Needs you, and persist pins across native Mac restarts (#301).
- Fix `#327` visual defects across both themes: keep only one active row highlighted in searchable pickers and the command palette, replace native browser markers on all inspector disclosures (including `Sources and versions`, `Parameters`, and `Original message`) with the shared chevron, lead the inspector with the claim title above the waiting-work queue, group consecutive same-claim running jobs and keep Agent activity filter chips on one horizontal row, tighten the `<900px` inspector drawer cap for 860×720 readability, and add `activity-drawer` visual baseline coverage.
- Open a claim from the **By domain** board or **Pinned** to see its next action, proof obligations, dependencies and recent activity. Resize the claim list, switch claims with **J** and **K**, and return to the same spot on the board with **Esc**. Items in **Needs you** still open in a floating window.
- Support D4-authorized cloud connections (via project standing `#355` import grants) alongside local Ollama models for two-reading source fidelity checks on pending public intake drafts while keeping restricted drafts strictly local-only, and document both paths in English and Chinese (#357).
- Add workspace-scoped per-role model selection (`Planning`, `Proving`, `Checking`) respecting project cloud-model authorization, display per-claim recorded model calls and cost (total and per role, counting omitted-cost attempts as calls only) in `ProofTaskPane`, and document roles in English and Chinese (#359).
- Added verification-gated multi-route research task dispatch (migration `0100`, `research_multiplier/workflows/research_dispatch.py`, `dispatch` CLI, and `docs/dispatch.md`) with durable PostgreSQL `SKIP LOCKED` leases, atomic pre-dispatch budget reservations, structured outcomes and handoffs, and crash-safe recovery without duplication (#365).
- Wired domain-independent verifier admission (`VerificationPlugin.verify_dispatch_delivery`, implemented for `lean-core` in `proof/lean_plugin.py`) into the normal worker entry (`research_progress.advance_cycle`) and unified Review Inbox (`workbench_sections.inbox`), enforcing target/definition/premise fidelity, route-scoped counterexample refutation, exact-once downstream unlocking, basis-withdrawal `needs_recheck` propagation, and coalesced replayable researcher blockers.
- Added `GET /api/project-canvas/dispatch` (`research_dispatch.project_map_overview`) with OpenAPI schema `ProjectCanvasDispatchResponse` to surface `#365` multi-route dispatch state, tried-route ledger, and replayed event projections on the Project Map (#366).
- Added `ProjectCanvasDispatch` panel and compact claim-card markers on `ProjectCanvas`, showing refuted routes (with exact receipt IDs), unlocked downstream tasks, needs-recheck/unknown-outcome counts, prioritized recent changes, and in-place route/attempt expansion without moving the canvas or resetting selection/focus. Refreshes on live workspace events and reconnects; stays hidden when no dispatch runs exist.
- Include separately identifiable machine verification, source fidelity, literature comparison/novelty assurance summaries and proof route/obligation/refutation records in milestone handoff snapshots and bilingual HTML/Markdown exports (#367).
- Add optimistic revision checks, soft archive/restore, optional proof-node references, and durable offered Research Issue origin links on workspace-private research ideas (#373).
- Add authoritative Agent eligibility and match-reason resolution (`workbench_agent_eligibility`) shared between Work previews and downstream claim revalidation, plus optional structured `capabilities` and `tools` on Team Agent profiles (#374).
- Add local automatic assignment for approved Research Issues with capability matching, one durable assignment per authorization, and the existing Squad review and recovery flow.
- Refs #402: Add migration `0094` (`rm.squad_run_branches` plus `begin_squad_branch`, `finish_squad_branch`, `retry_squad_branch`, and `join_squad_branches`), register the `literature-research` v1 Squad template alongside `execute-and-review`, implement deterministic deduplication/disagreement/coverage/source-drift merging in `research_multiplier/workflows/workbench_literature_squad.py`, and add offline and PostgreSQL regressions sharing the same scheduler.
- Locate the exact live placement of an accepted result or adopted scope revision from the project map, while keeping stale attachments readable in Work history.

Preview a proposed dependency between two frozen claims from an independently reviewed written Squad delivery, with its exact inputs, delivery and review.
- Reuse a bounded pool of verified human-role PostgreSQL Store connections across WorkbenchServer read and write requests while keeping SSE LISTEN connections dedicated, discarding connections on error or workspace/DSN drift, recovering from terminated idle connections, and closing all pooled connections on shutdown (#438).
- Clear all 17 remaining entries in `EXISTING_KERNEL_TO_LEAN_IMPORTS` by routing Lean capabilities through a domain-agnostic `VerificationPlugin` protocol (`protocol/verification_plugins.py` + `proof/lean_plugin.py`), and split `workflows/lean_search.py` and `workflows/desktop_library.py` into cohesive submodules while preserving all public entrypoints and test seams (#441).
- Extended Plugin Protocol v1 JSON Schemas (`plugin-manifest.schema.json`, `plugin-request.schema.json`, `plugin-response.schema.json`) and `docs/interfaces.md` additively for staged workflow and writing tools (`workflow_stages`, `ui_slot`, `workspace_bundle`, `customization`, `deliverables`, `reverse_proposals`) (#463).
- Added isolated subprocess plugin execution, workspace evidence bundle export, D4 permission enforcement, B7 input/output/customization SHA-256 pinning, unified Review Inbox surfacing (`review_plugin_deliverable`), approve/return review workflow with reverse Research Issue offers, migration `0099` (`rm.plugin_workflow_runs`, `rm.plugin_workflow_reviews`), and `plugin` CLI commands.
- Added managed plain-file customization storage, JSON Schema (`research_multiplier/schemas/customization.schema.json`), precedence resolution (`builtin < user < project`), safe malformed-file isolation, plugin schema-version upgrade warnings, D4 export sensitivity controls, and `customize` CLI commands (`list`, `inspect`, `validate`, `duplicate`, `enable`, `disable`, `export`, `import`) (#464).
- Added append-only customization digest pinning (`rm.customization_pins`, `rm.customization_pin_status`, `rm.pin_customization`, `rm.list_customization_pins`, migration `0098`) and included workspace `customizations/` in `project_archive` backup/restore round-trips.
- Add a compact folder and working-mode selector bar (`SourceWorkspaceBar`) showing local runtime, bound folder, Git worktree / plain-folder isolated-copy toggle (`direct` vs `isolated`), and project writeback consent across Research Issues and Settings, backed by `GET /api/squad-runs/source-workspace`, `GET/POST /api/source-writeback/consent`, and conditional atomic writeback (`POST /api/squad-runs/apply-writeback`) with base-hash verification, `O_NOFOLLOW` symlink checks, idempotent workspace receipts, and conflict-safe patch download fallback (#496).
- Enable single-pass squash merges for task PRs with `changes/<issue>.md` in `scripts/review_merge.py`, add batch release cutting (`scripts/check_package_version.py --cut-release`), and narrow `scripts/ci_scope.py` so verified non-Lean CLI and workbench/desktop/source workflows skip PR-time Lean regressions while keeping full PostgreSQL, offline, package smoke, and Web checks (#529).
- Stop committing generated Vite build output under `research_multiplier/workbench/app/` to Git, build it on demand in CI (`tests.yml`, `.github/actions/install-wheel`), local Playwright, and `desktop/macos/build.sh`, and support `RM_WORKBENCH_APP_DIR` + `tests/conftest.py` so pure-Python offline tests run without Node while production `WorkbenchServer` still fails closed when packaged assets are absent (#531).
- Isolate concurrent Workbench test runs and check that installed wheels serve the complete Workbench interface.
- Require valid PostgreSQL and Lean classifications before the release regression check can pass. Align contributor instructions with single-pass merges and installed Workbench verification.
- Replace the remaining CLI command in Team → Usage with an in-place monthly allowance form backed by `POST /api/model-budget`, tuck machine/environment diagnostics under a collapsible section on Team → Runtimes, replace forced raw-JSON authoring in `LemmaPlanPane` with a structured lemma-step builder (keeping JSON paste under Advanced), purge exposed migration numbers (`0081`) and PostgreSQL/database jargon from EN/zh-CN catalogs with a guard test, and support pressing `m` on a focused Project Map card to start keyboard move (#538, also completes #329).
- Add typed research link relations (`related`, `depends_on`, `extends`, `corollary`, `potential_link`), workspace-scoped Project Map idea nodes (`extension`, `corollary`, `potential_link`, `note`) via `GET/POST /api/project-canvas/ideas`, formal `claim.uses` dependency edges, and live named-Agent Squad activity badges on Project Map cards (#541, Refs #366, #373, #403).
- Configure multi-agent Squad workflows with an optional Proposer role, reusable thinking and methodology presets, per-role standing guidance, stage advancement and promotion rules, Proposer-assisted Research Issue drafting, and human-decision triage on the Research Issue board.
- Keep research idea links scoped to the draft that created them and let researchers retry a failed link without saving another issue. Fit to window now includes idea cards. Work shows when automatic assignment status is unavailable, offers a retry, and opens the remaining Needs you items with a clearer label.
- Stabilized the reviewed patch test so background polling no longer competes with source repair after a completed Squad run.
- Agent replies now show the saved Agent's avatar and name in Chats and the floating panel. Conversations with the same title are easier to distinguish. When live updates are healthy, idle projects skip redundant conversation refreshes. (#570)
- Keep the exact placement receipt open after attaching or dismissing a delivery on the project map. When the last matching delivery leaves a filter, the list returns to all placements. A failed refresh can be retried without submitting the decision again.
- Open the exact conjecture review directly from a waiting Work preview.
- Protect unsaved proof edits when changing desktop projects, and restore them if the destination cannot open.
- Retry a new desktop project by its original creation operation when the first opening fails.
- The command palette, claim reader and intake review browser tests now wait for pending request handlers to finish before closing the page. (#578)
- Offer the registered project chooser when the selected project needs an upgrade.
- Acknowledged premise proposals, premise decisions, and manual theorem saves immediately after server confirmation without waiting on unrelated query refreshes (#582).

- Replaced global `queries.invalidateQueries()` calls in `Workbench.tsx` with `recordedWorkbenchQueries` and `refreshRecordedQueries` in `web/src/shell/workspaceEventQueries.ts`, refreshing only affected proof, review, draft, and library data and omitting unrelated release-update, conversation, Agent-work, team, and desktop project-list queries.
- Removed the redundant `/api/theorems` invalidation in `TheoremPane.tsx` so draft saves and theorem confirmations trigger at most one theorem list read.
- Added read-only retry recovery (`Retry refresh` / `重试刷新`) when a subsequent refresh read fails after a confirmed write, while keeping rejected writes unconfirmed.
- Reuse the original direct-model conversation thread when retrying a creation request whose response was lost, while rejecting conflicting operation ID reuse and keeping explicit new conversations separate (#583).
- Restore the active placement filter, exact delivery version, visible row, and keyboard focus when returning to Work Results from an original Agent task, and explain cleared selections when the version is unavailable or the project changes (#584).
- Raise Find claim zoom to a readable scale and re-center within the post-inspector canvas width on dispersed project maps so Zoom to 100% keeps the target card in view while preserving overview zoom, manual pan, keyboard focus, and pending-link safety (#585).
- Keep waiting rows in the Work panel stationary when quick actions appear on hover or keyboard focus so later targets do not shift (#586).
- Distinguish active chat replies from assigned Agent work in Chats rows and headers, surface unavailable chat or assignment status explicitly, and clarify New conversation wording across English and Simplified Chinese without adding background polling (#587).
- Show when the exact Work delivery awaits human review and whether a formal check is recorded, including deliveries without a Squad placement preview.
- Refs #619: Add targeted `pnpm.overrides` for dev-only transitive dependencies `cross-spawn` (`>=7.1.1`) and `minimatch` v11 (`>=11.0.10`), regenerating `web/pnpm-lock.yaml` to resolve all 4 open Dependabot npm alerts without altering `minimatch@3.1.5`.
- Refs #623: Upgrade dev dependency `jsdom` from `26.1.0` to `27.4.0` so `web/pnpm-lock.yaml` resolves `parse5` to `>=8.1.1` (clearing `GHSA-wp8c-jm64-5g84`, the last remaining advisory in full `pnpm audit`).

## 1.0.245

- Add **Flip direction** on selected project map links and **Reset layout** (UI + `POST /api/project-canvas` `reset-layout` + `research map reset-layout` CLI) to clear saved card positions for the current workspace while keeping display links intact.

## 1.0.244

- Group research issues by recorded Work status and restore compact board navigation, scope, properties and handoff activity.

## 1.0.243

- Code-split Workbench pages and secondary panels with `React.lazy` + `Suspense` and dynamically load inactive i18n locale bundles (`en` / `zh-CN`) on demand, reducing the initial entry JS chunk below Vite's 500 KB threshold without changing CSP or runtime asset serving.

## 1.0.242

- Fix opening a saved research issue from its original link or recovered receipt after it leaves the recent Work list.

## 1.0.241

- Create a research issue directly in Work, optionally link a claim, and return to that claim on the project map.

## 1.0.240

- Open review PRs for completed functional outcomes and record the reason for any partial submission.

## 1.0.239

- Return from an Agent delivery to the same task queue, with its selection, scroll position and keyboard focus restored.

## 1.0.238

- Work Results preserves the original workspace, review and predecessor of historical deliveries. Opening a result verifies its original files before offering a link to the Agent task.

## 1.0.237

- Researchers can ask a Squad to propose a hypothesis for the selected goal. After independent review, they can inspect the hypothesis in the Squad report or Work results, dismiss it, or create a revised goal with the additional assumption. The decision retains both delivery receipts and the original frozen scope.

## 1.0.236

- Linked projects can remember a preferred patch working mode in device-local metadata. An authenticated researcher can retire the active isolated directory of an accepted Squad patch while preserving its files in a managed recovery location. The exact reviewed patch remains downloadable.

## 1.0.235

- Add synthetic visual baselines to Web CI for the map, proof graph, inspectors, Decision records, Claims, Library and Agent chat at three window sizes in light and dark.

## 1.0.234

- Work shows the assigned executor, reviewer, and approved patch directory. Researchers can inspect delivery placement on the project map and locate the claim for an attached delivery.

## 1.0.233

- Retire the unused adapter that could overwrite a linked source after its final version check. A reviewed patch marked `ready` matched the source at the time of the check. Researchers can export the exact accepted patch for deliberate incorporation, including after an external edit.

## 1.0.232

- Update the workbench development dependency `@types/node` to 26.6.11.

## 1.0.231

- Local Squad patch runs can bind an approved source folder directly or stage their exact deliveries in a run-specific Git worktree or selected-file copy. Resumed review checks the recorded directory and delivery before dispatch.

## 1.0.230

- The private project-map query now pages Work results with their recorded placements, exact delivery and review references, and current source-pin and claim status.

## 1.0.229

- Reuse an on-demand local PostgreSQL test instance with isolated regression data.

## 1.0.228

- Manage separate Git worktrees for linked project folders from Trellin’s File menu, with safe cleanup.

## 1.0.227

- New Project in the macOS app can start from a folder, a PDF paper or a blank project. Researchers can preview selected source text, edit a local draft and choose which map items and relations to keep before creating the project.

## 1.0.226

- The private desktop intake launcher can suggest supported files from a selected folder using a bounded, read-only metadata scan.

## 1.0.225

- Show confirmed research questions, source suggestions and their relationships on the project map.

## 1.0.224

- Restore the last linked project reliably when reopening Trellin.

## 1.0.223

- Keep routine Squad deliveries in Work history and open the exact owning run when a decision is needed.

## 1.0.222

- Private Workbench Agent Work reads identify the Squad run and stage that own each visible Squad task, including verified archive history.

## 1.0.221

- Record issue and Agent claim completion through the owner merge command, with safe retries after a successful merge.

## 1.0.220

- Show outcomes, file names and available actions first in Results, Review and Work publication. Keep exact verification details collapsed.

## 1.0.219

- Review the two local source fidelity checks alongside each pending formalization before deciding whether to accept it.

## 1.0.218

- Select an exact version of a tracked source file when publishing a Work issue from a saved proof note.

## 1.0.217

- Pin exact saved private proof notes on the project map and reopen the original note revision or proof node.

## 1.0.216

- Resolve the recorded Squad template version while preserving approved Execute and review v1 plans.

## 1.0.215

- Add authorized conditional atomic source writeback (`research_multiplier/workflows/source_writeback.py`) with project-level default-on-after-consent storage in workspace metadata, descriptor-verified `O_NOFOLLOW` pre-commit rechecks, unified diff application, conflict-safe patch-export fallback, durable attributable receipts, and deterministic fault-injection regressions.

## 1.0.214

- Add guided Lean 4.19.0 environment status and preparation workflow (`research_multiplier/workflows/lean_setup.py`, `/api/lean-setup`, `/api/lean-setup/prepare`), readable EN/zh-CN Lean compiler error translation with collapsed `TechnicalDetails` raw logs, and an on-demand Lean verification setup card in Workbench Settings.

## 1.0.213

- Add Gemini API, DeepSeek API, OpenAI-compatible, and Anthropic-compatible custom `base_url` model connections with HTTPS/loopback validation, Keychain-only secret storage, backward-compatible SQLite `base_url` migration, and Workbench Connections UI support.

## 1.0.212

- Add a shared collapsed `TechnicalDetails` component (`en`/`zh-CN`) and move raw SHA-256 digests, UUIDs, and generation/revision metadata into collapsed technical details across Squad approvals/timelines, Agent tasks, Goal review, and the Foundation inspector without reducing auditability.

## 1.0.211

- Move version and changelog assignment to merge time via per-PR `changes/<issue>.md` files, CI validation in `scripts/check_package_version.py`, and owner stamping in `scripts/review_merge.py --stamp`.

## 1.0.210

- Shard Playwright E2E checks across 3 parallel CI runners under the `Web interface (React)` gate and eliminate in-flight `route.fetch()` teardown races in `review-signer.spec.ts` and `needs-you.spec.ts`.

## 1.0.209

- Refresh Work input status when a tracked local source changes or its first reopened observation becomes available.

## 1.0.208

- Attach or dismiss an exactly reviewed Squad delivery from its Work Results preview, with a durable placement receipt.

## 1.0.207

- Explore frozen Lean statements, prerequisites and exact proof receipts in the read-only Learning view.

## 1.0.206

- Reject a new Squad run before approval when the first executor is known to exceed the approved project model budget.

## 1.0.205

- Parallelize PostgreSQL (2-shard in-repo + compatibility) and Lean (in-repo + `--workers 4` compatibility) release regressions in CI with SHA-pinned Lean 4.19.0 and Mathlib fixture caching and fail-closed Lean PR scope gating.

## 1.0.204

- Cache Python `pip` and web `pnpm` dependencies in CI workflows, add `pnpm audit --prod` with `i18next` upgraded to `26.3.4`, and warn or fail on unused `pip-audit` exceptions.

## 1.0.203

- Read recorded proof model usage and cost coverage for the exact frozen claim through the proof-task snapshot.

## 1.0.202

- Preview two separate on-device readings of an exact pending Lean intake item through the workbench review backend.

## 1.0.201

- Open the exact recorded proof evidence directly from its verified project-map node.

## 1.0.200

- Inspect the exact Lean check, source fidelity state and scoped literature comparison for a Work result.

## 1.0.199

- Offer an exact saved proof note as a Work direction and recover a lost issue receipt from the project map.

## 1.0.198

- Choose bounded alternate Lean proof routes on an existing local model adapter, with the approved route policy fixed across restart.

## 1.0.197

- Authorize an exact Squad run from Work and follow recorded execution, review, rework and reporting.

## 1.0.196

- Reject unsupported fixed Squad capabilities in the plan preview before researchers authorize a run.

## 1.0.195

- Isolate the GitHub CLI used by offline branch inventory tests and restrict weekly report publication to GitHub Actions.

## 1.0.194

- Browse recorded Work deliveries and evidence by exact version, and preview their authorized placement on the project map.

## 1.0.193

- Configure named Squads in Team with distinct executor and reviewer bindings, a versioned workflow preset, and revision-aware editing.

## 1.0.192

- Show frozen definitions and assumptions above their claims on the project map, with exact Library versions and their recorded uses.

## 1.0.191

- Show recorded delivery placement decisions consistently in Work history, totals, and delivery detail.

## 1.0.190

- Confirm or dismiss a reviewed Squad delivery's contextual attachment and read the decision after reopening.

## 1.0.189

- Read review and recheck details only for the evidence records in a requested page.
- Add a repeatable scale comparison for workspace deliveries before and after the paged query migration.

## 1.0.188

- Preview the exact proof-graph target of a reviewed Squad delivery with its recorded Work context.

## 1.0.187

- Page all visible Work deliveries, including archived history and exact Squad receipt associations.

## 1.0.186

- Open a recorded Work result directly by task ID, including its exact reviewed delivery when available.

## 1.0.185

- Trace exact Squad deliveries and accepting reviews from a Work results lookup.

## 1.0.184

- Pin all GitHub Actions in `.github/workflows/` to 40-character commit SHAs, add offline verification for workflow pins and dated exception policies, and run `pip-audit` against the installed package and extras in CI (`scripts/audit_dependencies.py` + `.github/pip-audit-ignore.json`).

## 1.0.183

- Export an accepted Squad patch from an open Agent Work record in the native Mac File menu.

## 1.0.182

- Persist directed display links on the project map (`source -> target`) with automatic migration for existing undirected SQLite links, render directed links as arrows while preserving legacy undirected links, and lay out unpositioned claims top to bottom by recorded derivation order (`uses`).

## 1.0.181

- Export an exact reviewed patch and identify linked-source conflicts before incorporation.

## 1.0.180

- Retrieve an exact patch accepted by a local Squad and check it against the current linked source.

## 1.0.179

- Invalidate `intake-review` and `decision-records` TanStack Query caches on matching live workspace SSE events so open intake review and decision history views stay current without manual reloads.

## 1.0.178

- Split the monolithic `research_multiplier/workbench/server.py` into focused route, parameter validation, and shared error-registry modules (`errors.py`, `params.py`, `routes_api.py`, `routes_v1.py`) while preserving all HTTP routes, headers, and error contracts.

## 1.0.177

- Move `json_default` to `protocol.serialization` and `prepare` to `proof.packaged_lean`, eliminating the last two reverse CLI imports (`EXISTING_REVERSE_IMPORTS` is now empty).

## 1.0.176

- Add bounded keyset pagination, workspace-scoped cursors, and direct result detail for workbench work results and evidence reads.

## 1.0.175

- Attach a verified source to a restored project and approve fresh Work using its new file references.

## 1.0.174

- Bind exact linked text inputs to local Squad approval and reuse them in review and archived history.

## 1.0.173

- Expose the verified project backup and upgrade in Trellin’s native File menu.

## 1.0.172

- Recover prior Work, Squad runs, exact deliveries and reviews in a restored project. Keep archived assignments read-only and require a new approval for new work.

## 1.0.171

- Run approved Squad Work through execution, exact review and one bounded rework, with durable progress and explicit recovery for uncertain model calls.

## 1.0.170

- Add a repeatable evidence-history benchmark and a small PostgreSQL regression for the existing results list.

## 1.0.169

- Preview where a selected research Work item can be associated with an exact recorded evidence receipt. Show stale or unavailable inputs before any placement.

## 1.0.168

- Back up and upgrade compatible desktop projects to the installed package's migration head.

## 1.0.167

- Use the CLI to read and arrange the local project map.

## 1.0.166

- Add private result detail for an exact evidence receipt.

## 1.0.165

- Expose exact frozen definition and hypothesis dependencies for the project canvas.

## 1.0.164

- Add a named Squad preset and validate recorded Work inputs in its private preview.

## 1.0.163

- Index recorded research evidence and its exact claim references in the private Workbench.

## 1.0.162

- Add a read-only Workbench index for recorded Agent deliveries and exact reviewer handoffs.

## 1.0.161

- Confirm a source-checked proposal into a managed project, retain the accepted draft for reopening, and resume the same project on confirmation retry.

## 1.0.160

- Generate a local project draft before creation, with source-grounded items and suggested dependencies.

## 1.0.159

- Preview selected PDF text through the macOS launcher with physical page numbers, the original file digest and explicit extraction limits.

## 1.0.158

- Add a read-only native intake preflight for explicitly selected text files before project creation. Return local source provenance and report unreadable or changed inputs.

## 1.0.157

- Reduce idle shutdown waits in offline Workbench HTTP fixtures.

## 1.0.156

- Batch Workbench Threads and Atlas database reads while preserving per-claim activity, notes and graph limits.

## 1.0.155

- Save private research Work offers with verified linked-file digests. The local Work API reports when a recorded input needs recheck and preserves prior offers and reviews. Existing projects can enable this with Back up and upgrade to database revision 0085.

## 1.0.154

- Observe registered linked-file references during a native desktop session and recheck their current contents after reopening. Expose the current local observation to the authenticated workbench.

## 1.0.153

- Track selected linked-source references locally. Check external changes after reopening and repair missing paths to an explicitly chosen file matching the recorded hash.

## 1.0.152

- Verify the saved identity of a linked folder before checking references. Older projects still open, and their linked source can be confirmed through the local rebind operation.

## 1.0.151

- Add local backend operations to rebind a linked research folder and verify selected file references by hash. The original files stay under the researcher's control.

## 1.0.150

- Opening an ordinary research folder links it to a workspace in the Trellin library. The same folder reopens that project, and existing workspaces continue to open at their registered locations.

## 1.0.149

- Add a backend preview for preparing a Work issue draft from an inline research question or an exact saved private proof note.

## 1.0.148

- Add a read-only v1 endpoint for a claim's proof graph and verified ledger.

## 1.0.147

- Add a read-only v1 endpoint for a claim's recorded proof activity and guidance.

## 1.0.146

- Provider failures no longer pause Lean proof routes as mathematical stalls. Resumed runs recover the correct stall count from existing checkpoints.

## 1.0.145

- Add the workspace-scoped v1 Agent work task detail with its OpenAPI contract.

## 1.0.144

- Add a read-only v1 Agent work list with a workspace-scoped OpenAPI contract.

## 1.0.143

- The **If withdrawn** preview uses a neutral background when it is empty, loading, or ready. An error fetching the preview still uses the error background.

## 1.0.142

- A claim's inspector shows its **Verified ledger**: checked lemmas that earlier proof rounds left behind, with the route that used each one or **Not used yet**, and **Tried routes**, the directions whose closing proof Lean rejected, whose obligation was refuted or that need recheck, with where each stopped and why. Entries on the graph select their node.
- The ledger is built from the records the proof graph already reads, and `GET /api/graph` returns it as `ledger`. The next proof round reads route failures through the same function, so the researcher and the model see one account. No migration.

## 1.0.141

- Importing is one step: choose or drop a file (or paste text), and **Organize**. The dialog names the file, its size and the model that will read it; the title comes from the file name and the model is the one last used for the project. Title, model, research objective and the text are under **Advanced options**, remembered per project. Without a usable model, one line links to model connections. The native file chooser is gone.
- A connected cloud model is allowed once per project for imports instead of a preview before every request. Trellin records who allowed which connection and when, and each import's authorization points at that grant (D4). **Team → Runtimes** shows the permission beside the connection and can withdraw it; removing or changing the connection ends it.
- New routes `GET /api/project-intake/grants`, `POST /api/project-intake/grant` and `POST /api/project-intake/revoke`; `POST /api/project-intake/public-preview` is removed and `public-draft` no longer takes a token. No migration.

## 1.0.140

- The project map header has one **+** button (**Add to project**) in place of **Add theorem** and **Research actions**, and the map's **Link selected claim** and **Find claim** become icons too; each tool shows its name on hover and focus. In the **+** menu, **Paper, notes or code…** opens the import (formerly **Organize with AI**), and **New theorem…** the theorem form. The command palette uses the same names.
- Drop a text, Markdown, TeX or Lean file on the project map to import it: its text and name fill the import form. A project without claims shows a drop area in the middle of the map with **Choose file…** and **New theorem…**. A PDF or a file over 18 KB says so in the form.
- **Local lemmas**, **Premises** and **Research references** move to the claim's context menu on the map, and say why when they are unavailable.

## 1.0.139

- Opening, stepping through or closing the floating window no longer moves the Work board. It used to scroll the open claim's card beside the window, which slid cards under the pinned domain column and cut off their titles. The claim stays marked, and the board scrolls by hand to bring a card out from under the window.

## 1.0.138

- In the dark theme, primary actions such as **New claim**, **Approve and next** and **Handle** are a light neutral with dark text instead of the pale blue that marks selection and focus. The light theme keeps its navy actions.
- The project tile at the top of the rail is the brand navy with a white letter in both themes.

## 1.0.137

- **Review** becomes **Decision records**: the decisions you and others recorded, newest first, with who decided, the reason and when. It covers results approved or returned, starting scopes confirmed and claims frozen, withdrawn or restored, filters by kind, and opens a decision's claim. It no longer lists waiting items beside Needs you, and an item still opens on its own page from Needs you.
- The Inbox is retired: its items were the waiting items Needs you lists, and its read and archive marks did not outlast the window. Its old address opens Work.
- A verified result is approved with **Approve and next** (**⌘↵**) or returned with **Return**, and two suggested reasons fill the reason field. After a decision on its page, the next waiting item opens.
- Opening the floating window no longer narrows the board's columns: the room to scroll a card clear of the window is added beside the board instead of taken from it.
- Review's context no longer shows the result's checksum.
- New read route `GET /api/decision-records` for the workbench, from the existing decision log and intake confirmations; no migration.

## 1.0.136

- **Needs you** is the one count of what waits for you. The rail badge counts the same items, and chips under the heading narrow the list, and **Go through**, to one kind. Review and Inbox under Records no longer show counts of their own, the status bar shows Agent activity only, and the **Waiting for review** view is gone, because Needs you covers it.
- **Handle**, **Go through** and a claim card open a window floating over the Work board, below the page header, instead of a panel beside it. The board keeps its layout, and the claim the open item belongs to is marked and scrolled beside the window. Drag the window's left edge, or use the arrow keys on it, to resize it between 420 and 900 pixels; a double-click restores the default, and the width is remembered. A double-click restores the default width of the other dividers too.

## 1.0.135

- A starting scope waiting in **Needs you** or **Review** is confirmed in the workbench. It shows the title, objective, sensitivity, starting statement and each outstanding item with its wording, Lean and status; choose **Confirm** or **Omit** for each, add a Lean proposition where a confirmed item has none, and record one reason. Items matching the Library are listed as reused, with their version. Drafts from the workbench, the command line, an Agent or a frozen target all open here.
- Review items that the workbench cannot record yet say so instead of showing a command, and no longer show raw checksums. Every review item kind has an English and Chinese name, and **Needs you** marks scopes, statements and sources to confirm as **To confirm** rather than as questions.
- On the **Review** page, **Handle** in **Needs you** opens the item in the page instead of a second copy in the side panel.

## 1.0.134

- Work cards show how each claim was established: **Lean-checked**, **Certificate-checked**, **Audited proof** or **Counterexample**, with a check when Review approved that evidence, and **Numeric support** on an open claim that only a numeric check supports. The marks come from recorded evidence; nothing new is stored.
- Cards list the claims a claim's current formalization relies on and how many claims rely on it. Pointing at or selecting a card highlights both sides and dims the rest; the side panel lists them under **Relies on** and **Used by** and opens each in place.
- A **Ready to advance** view lists open claims whose prerequisites are all proved.
- `/api/project-canvas/claims` adds `assurance` (decisive evidence kind and review status, and other verified evidence kinds) and `uses` to each claim, derived from existing records with no migration.

## 1.0.133

- Added workbench review endpoints `GET /api/intake-review?intake=<id>` and `POST /api/intake-review/confirm` so pending `confirm_intake` inbox items—including CLI/notes, model-assisted, and target-first drafts—can be inspected with matched reused library versions and frozen target scope, and confirmed directly through the existing human-reviewed intake workflow with bound local-researcher attribution.

## 1.0.132

- The Work side panel opens beside the board instead of over it: the board gives way, and the border between them resizes the panel by dragging or with the arrow keys. The width is remembered.
- Each Work panel section folds from its heading and stays folded. A record page's own groups, such as Library's kinds and sources, hang indented under its entry and fold with it, so moving between records no longer changes the bottom of the panel. Views and records carry small icons.
- A long Lean statement in a claim preview scrolls inside its box, and in the side panel it wraps in full, instead of running over the buttons below it.

## 1.0.131

- The light theme is paper: the rail, panels, page and board use warm off-white tones, cards are paper white, and text uses the brand's ink. The dark theme is unchanged. Contrast, selection and focus colors still follow the same tokens and pass the existing checks.

## 1.0.130

- The **Work** panel starts with **Needs you**: results to approve, questions to answer, failed checks and Agent deliveries, newest first, each in one row whose **Handle** and **Open page** actions appear when you point at it or focus it. **Views** count all claims, claims waiting for review, running work and blocked claims; **Pinned** keeps the claims you pin on this device; **Records** opens Inbox, Review, Agent tasks and Library. Domains moved from the panel to **Filter**.
- **Handle**, **Go through** or a claim card opens a side panel beside the board, which stays where it was. Waiting items open in the existing review, question and delivery forms; recording a decision moves on to the next item. A claim shows its code, status, obligations, statement and Lean, and can be pinned. **J** and **K** move through the list, **Esc** closes the panel, and the shortcut sheet lists them.

## 1.0.129

- The **Work** board fits the window: columns share the width up to a comfortable card width, and statuses with no claims other than In progress and Proved no longer take a column, so a typical window shows the whole board without scrolling sideways. In a narrow window the domain names and the corner above them stay at the left together, cards slide under a soft edge that appears only while scrolled, and nothing covers a card's code. Column counts stay beside their status name.

## 1.0.128

- **Work** opens on the claims board, now one row per domain and one column per status. A domain row folds to one line of counts and stays folded. Each card shows the claim's code, its title in the math typeface, whether work is running on it, and one segment per proof obligation (verified, running, open or failed). Proved claims can show as one line, and each cell shows a few cards before **Show N more**. The header has **Search**, **Filter**, **Display** and **New claim**; active filters appear as removable chips. **Display** chooses the layout (by domain, status board, list or table), density, how proved claims show and cards per cell. The rail's Work icon is now a list of proof obligations.

## 1.0.127

- **Review**, **Add theorem** and the paper import confirmation record decisions as the project's local researcher and show **Recorded by** with that name, instead of asking for **Your name**. A project database without a local identity still asks. The inbox response's `review_identity` adds the researcher's `display_name`.
- **Chats** opens on the most recent Agent conversation, or the first saved Agent's chat when there is none. The floating **Agent chat** starts a new conversation with the same Agent selected; the picker still changes it. A new conversation keeps its Agent while it is being created, so its draft and first message stay together.
- Empty and unavailable pages in **Inbox**, **Agent tasks** and **Automation** say why and offer one next step: **Open Review**, **New task**, **Back up and upgrade** in the app, **Try again**, or a link back to all items.

## 1.0.126

- Added `scripts/architecture_map.py` and the generated `docs/architecture-map.md` package dependency map (P1.7, decisions A1–A3). The offline boundary tests now reject new reverse entry imports, new kernel-to-Lean imports, new Lean-named modules in kernel packages, stale allowlist entries, and drift between `docs/architecture-map.md` and source imports. Engineering audits can query PR and commit change impact radius via `python scripts/architecture_map.py impact`.

## 1.0.125

- Trellin now rebuilds a missing library registry or lock file from its managed workspaces' `.trellin-managed.json` markers, including after **Move Data…**. The last opened project and selected node are stored by project ID in the library's own settings instead of macOS preferences; existing `lastWorkspaceV1` values are migrated once and then ignored. `desktop/macos/build.sh` gives development and trial builds separate bundle identifiers (`org.researchmultiplier.trellin.dev` and `--trial`), reserving `org.researchmultiplier.trellin` for `--release`, and no error or notice text directs the researcher to Storage settings or a library location.

## 1.0.124

- **Automation** starts from **New automation** and two templates backed by the existing rule engine: **Reuse and reduce Lean proofs** (zero model calls) and **Watch verified evidence**. Claims that are not ready say what is missing. Choosing a claim records a proposal for review; nothing runs until you approve that exact rule, and the first run starts when the project worker is free. Rules waiting for approval have **Review and approve**, and **Stop** keeps results and run history. The page no longer shows command-line instructions, and its filters appear once rules exist.

## 1.0.123

- **Add agent** starts with a choice of roles: Lean prover, Literature scout, Independent reviewer and Research planner, or **Start blank**. A role fills in every field and selects the first working model connection, so a new Agent needs only a review and **Create agent**. With no saved Agents, **Chats** offers the same roles and opens the new Agent's chat with the composer ready. Saved Agents stay listed in **Chats** with their description, and opening one focuses the composer.

## 1.0.122

- Project backups, restores and the desktop **Back up and upgrade** pick `pg_dump` and `pg_restore` by the server's major version instead of using the first ones on `PATH`. They look on `PATH` and in the usual install locations, such as Homebrew `postgresql@N` and Postgres.app, so an older client earlier on `PATH` or a Finder-launched app no longer makes the backup fail. When no suitable client exists, the message names the installed and required versions. `doctor` reports the client that will be used.

## 1.0.121

- `research withdraw-claim CLAIM_ID --actor --reason` withdraws an open claim that cannot proceed, and `--superseded-by CLAIM_ID` links the corrected claim that replaces it. Withdrawn claims leave the project map and claim lists; their contract, evidence and decisions stay in history. `research withdrawn-claims` lists them and `research restore-claim` brings one back. Migration `0084` adds the withdraw and restore decisions; Trellin offers the project upgrade.

## 1.0.120

- `intake preview-target`, `intake freeze-target` and `intake draft` stop a Lean proposition that the statement audit would reject, before anything is frozen. The message names each construct, such as an instance binder `[Fintype X]`, `ℕ`, `|a - b|`, `∑` or `∈`, with an accepted rewrite. A statement frozen earlier that `lean draft-theory` rejects now gets the same explanation. The Lean guide lists the accepted syntax and the common rewrites. The audit itself is unchanged.

## 1.0.119

- The project Trellin creates is named **My research** (我的研究) instead of Library, and an earlier default named Library is renamed on the next launch. Once you have a project of your own, an empty **My research** leaves the project switcher; it still opens when nothing else can. Each project in the switcher has **⋯** to rename it or remove it from the list. Removing keeps the folder and database on this Mac, and **Open Folder…** adds it back under its last name.

## 1.0.118

- The open claim and node are in the workbench address (`#workbench/claim/<id>/node/<id>`). Back and Forward move between the map, the claim and the claim opened before; another node in the same proof replaces the address instead of adding a step. A copied address opens the same proof in a new window or after reload, and an address whose claim or node is gone opens the map or the goal with a notice.

## 1.0.117

- Agent tasks has one name everywhere; "Agent work" is gone from the interface. The Work → Inbox page shows only the Work entries, and the Agent tasks filters appear only on Agent tasks. Agent activity opens from the bottom bar, whose drawer now links to the full activity page; it no longer repeats as a Work entry. Team → Jobs stays, as the per-job table with model, provider and run time.

## 1.0.114

- Agent work resumes polling after a temporary connection error. Work that may have already run still follows its recorded lease and review history.

## 1.0.113

- The floating Agent chat can be resized as soon as it opens. Its handles stay in the same place during the fade-in.

## 1.0.112

- Contributors' local information stays out of the public repository. `scripts/check_privacy.py` finds local paths, temporary directories, personal email addresses and your own private terms in files, issue or PR text and commits. CI scans every tracked file, and the owner merge preflight refuses a PR that fails the scan. The rule is in `AGENTS.md`, `CONTRIBUTING.md` and the engineering guide.

## 1.0.109

- Settings changes things in place and no longer sends you to other pages: model connections and runtimes stay in **Team**, automation rules in **Automation**. The gear opens Settings in one click, and **Help** has its own icon at the bottom of the rail. Storage notes say "on this Mac" in the app.

## 1.0.108

- **Home** opens a full-width project map with connection status beside the zoom controls. **Claims** is under **Work**, and existing Claims links still work.
- Space panels and page headers use the same layout. Resize the navigation panel once and its width carries across spaces.

## 1.0.107

- The left rail now has five spaces, as in Multica: **Home** (project map and Claims), **Work** (Inbox, Review, Agent tasks and the Library), **Chats**, **Team** and **Automation**. Each space's panel lists its pages, and pages no longer repeat an entry the panel already has.
- Projects are switched and created from the tile at the top of the rail. **Open Folder** and the library location moved to **Settings → Advanced**. The Switch view and Refresh buttons are gone from the sidebar header.

## 1.0.106

- The screens Trellin shows before the workbench opens now match the workbench: a centred panel with an icon for the kind of problem, one primary action that fixes it, and the path and error code behind **Show Details**. Problems with a project lead back to **Open Library**; opening another folder is offered only after you chose one.

## 1.0.105

- Trellin no longer stops at "Cannot open the Trellin library" when the last project cannot be reopened, for example a project saved by another Trellin installation. It opens your library instead and shows a short notice with **Open Project…**. The last project is now reopened by its ID through the active library.

## 1.0.104

- The project sidebar starts folded when there is only one project or the window is narrower than 1,200 px, so the map keeps room beside the inspector. Opening the inspector refits the map until you pan or zoom.
- Selecting rows in Claims and Agent work no longer moves the list: the selection bar floats over the bottom edge.
- Primary actions that open another page no longer show a link underline, and canvas handles and legend toggles have full-size hit areas.
- A browser check covers every page at three window sizes in light and dark for clipped text, hidden cards and other layout faults.

## 1.0.103

- The owner merge command checks the current PR claim, patch version and required checks on the reviewed commit before merging.

## 1.0.102

- Maintainers can preview and retire recoverable merged branch heads. A weekly GitHub report tracks pending branch reviews.

## 1.0.101

- Contributor issues record difficulty, model fit and verification requirements. The contribution guide documents fork-based claims and the model score reference.

## 1.0.100

- Agent work has an Inbox for pending reviews, questions, failed runs and Agent deliveries. Preview each item, mark it read or archive it, and undo the last change while the project stays open in this window.

## 1.0.99

- Select several claims or Agent tasks in List and Table. Shift-click or use the keyboard to select displayed rows, then copy their exact record IDs.

## 1.0.98

- Proof headers show the selected node’s place in the claim, with links back to its goal and the project map. Agent handoff details link to the original delivery in their header.

## 1.0.97

- Claims and Agent work can switch among Board, List and Table. Each page remembers its layout on this device, with the same recorded details and actions available in each view.

## 1.0.96

- Open a saved Agent’s name to view its project activity, edit its existing instructions, check the model connection, assign a task, or continue chatting.

## 1.0.95

- Settings groups the existing controls and links. Search in English or Chinese to jump to the matching setting or open its page.

## 1.0.94

- The Settings and Help menu uses a gear icon and shows a Settings tooltip.

## 1.0.93

- When dragging a research link, the project map marks both points where the link will attach. Keyboard focus uses a thin outline inside the map.

## 1.0.92

- Navigation, project and chat selections and selected Library rows now use a soft background fill. Keyboard focus keeps its own outline.

## 1.0.91

- In narrow proof windows, the withdrawal inspector gives affected records room to show their full names and places the count below the heading. The preview bar stays above the graph.

## 1.0.90

- The proof graph keeps status names and counts readable across window sizes. When the graph is too narrow for the labels, open them from the Status button.

## 1.0.89

- Agent chat opens in the same lower-right floating panel across work areas, clear of the inspector and canvas controls. Resize its edges or corner, use the keyboard, or maximize and restore. Trellin remembers your preferred size.

## 1.0.88

- Agent work, Claims and Review have separate destinations in the rail. Agent work includes the project activity list, and task details scroll below their header. Existing Agent work links still open the same task.

## 1.0.87

- Inspector tags and status labels wrap within the pane, and actions that need more room are available in **More inspector actions**.

## 1.0.86

- Dragging a research link previews its saved route over the target card. Select a link to see both claim names without covering cards. Use Undo after removing a link to restore it.

## 1.0.85

- The graph and inspector report the same withdrawal-impact total across claims and mark the selected premise as the preview target.

## 1.0.84

- The proof graph’s References view highlights recorded proof uses and allowed premises, shows planned steps as quieter dashed lines, and explains the line styles in English and Chinese. The legend follows the current view.

## 1.0.83

- Narrow proof and map windows use a details drawer and a separate zoom footer. The selected proof node and nearby map cards stay in view when the inspector opens or the window changes size.

## 1.0.82

- Open a verified result directly from its inspector, review queue or bottom-bar review count. Activity and review lists show the result and its claim, and Command/Control+Enter records the chosen decision with its reason. (#215)

## 1.0.81

- Proof node order and reference codes stay consistent when switching the interface language.

## 1.0.80

- Proof nodes show running jobs as a spinner and count inside the card. Selection has a separate outline, and the spinner stays still with reduced motion enabled.

## 1.0.79

- Contributors can run `python scripts/tasks.py branches` to read branch lifecycle, PR evidence, and worktree status without changing Git references.

## 1.0.78

- Selected map cards, proof nodes and review rows use a Navy outline and tint, with separate hover and keyboard-focus states. The light project map has a more visible dotted grid.

## 1.0.77

- Help includes short guides for the project map, Agent work and proof review. All guide links open real pages inside Trellin, and the window and Help use the Trellin name in both languages.

## 1.0.76

- Empty Agent chat and activity panels size to their contents. Start with a draft suggestion or open Agent work from the compact panel.

## 1.0.75

- Draw research links from claim handles, select links directly for removal, and use the same actions from the keyboard (#196).

## 1.0.74

- Press **?** to see keyboard shortcuts. Choose **Move card** from a project card’s context menu to preview its new position with the arrows. Enter saves the position and Escape cancels.

## 1.0.73

- Agent chat opens below the workbench graph and suggests drafts for the selected claim or proof node. A checked history control keeps earlier messages out of the outgoing request while preserving the conversation.

## 1.0.72

- Double-clicking a project map card opens its proof even when the inspector starts closed in a narrow window. A single click highlights the card before the inspector opens.

## 1.0.71

- Search proof nodes by title from the command palette. The open claim appears first, followed by other recent claims. Menus, tooltips and Help display shortcuts for the current platform.

## 1.0.70

- Proof graphs open at a readable zoom and can fit all recorded nodes in the window. Node cards wrap titles and show activity counts. The inspector shows complete formulas, Lean statements and recorded work details. Open Edge styles to read the legend.

## 1.0.69

- Keep the proof task first in the inspector and move secondary actions into a menu when needed. Double-click or press Enter on a project card to open its proof, and keep adjacent cards in view when resizing the inspector (#198).

## 1.0.68

- The project map, Claims board and inspector explain when no proof obligations are recorded. Proved claims keep their proof status, and result links open the exact records awaiting review.

## 1.0.67

- Open Agent activity to see recorded proof and model jobs, Agent work, conversations and results to review in one list. Filter by state and open the original work from each row. The footer, Team, Claims and Chats share the same activity counts.

## 1.0.66

- Light and dark themes use the Trellin Navy accent for selection, focus, primary actions, and running work. Page, section, and card headings have distinct sizes. Team opens on Agents, and Environment check has its own section under Runtimes.

## 1.0.65

- Library rows show an edit icon on hover or keyboard focus. The table and inspector use monospace for Lean declarations and the body font for plain-language names.

## 1.0.64

- The command palette shows icons and keyboard hints. Use `#` to find claims and their proof references, or `@` to find Agents. Map and proof menus display shortcuts for actions that support them.

## 1.0.63

- Each workbench area gives its main action one filled button. The project map uses icon toggles for Details and Global map, with keyboard shortcuts and visible pressed states. Find claim uses the same outlined style as neighbouring actions.

## 1.0.62

- Claim details lead with the title, followed by the current state and actions. Cards omit repeated column states and use an empty progress mark when a claim has no recorded obligations. The project map heading uses the registered project name or the opened folder name.

## 1.0.61

- Start typing in Agent chat or Chats immediately. Choose a recipient in the composer with @, use a starter to fill a draft, and carry the same thread draft between the dock and Chats.

## 1.0.60

- Open a claim’s proof in the main canvas from its details, context menu, or the command palette. Return to the same project map and camera with Escape. On Mac, a library with one project starts with the project sidebar folded.

## 1.0.59

- Project map cards, the claim inspector, and Claims show the verified and total recorded obligations for the current statement, alongside the current review, decision or verification state.

## 1.0.58

- Press ⌘K or Ctrl+K from any workbench page to find claims, Lean proof references, Library entries, conversations and Agents. Pick a recent item or open an existing research action with the same confirmation steps.

## 1.0.57

- Right-click a project map card or proof node to use its research actions, copy a saved reference or Lean statement, and find related Library sources. Shift+F10 also opens the menu.

## 1.0.56

- Search for claims, Agents, conversation tasks and models from the active page. Workbench menus open beside their controls and support arrow keys, typeahead, Escape and focus return.

## 1.0.55

- Workbench controls and project cards show consistent hover, press and selection states. The claim inspector and Global map use the shared entrance timing, and floating controls share one shadow.

## 1.0.53

- Buttons, cards, list rows and menus ease between states instead of jumping. Menus, the Agent dock and dialogs fade in, and corners and shadows follow one scale. With reduced motion turned on in macOS, nothing moves.

## 1.0.52

- **Global map** opens in a corner of the project map that leaves the claim cards visible, or at its compact size without covering the selected claim when the window is small. Claims that have no recorded steps yet appear as separate points in the overview.

## 1.0.51

- Dropdowns in forms, filters and the proof note composer show their whole selected option. They share one flat style with a theme-aware arrow, and form dropdowns line up with the text fields beside them.

## 1.0.50

- In Chats, switch a saved Agent’s tasks from the task title in the header. The menu shows the current task and its recorded state. Reopen earlier unassigned conversations and proof activity from Conversation history.

## 1.0.49

- Keep the project map visible while inspecting Lean proofs, proof tasks, and review. Open Agent Chat from any page or attach the selected proof node explicitly from its details. Use Activity to check saved Agent tasks and their replies.

## 1.0.48

- Assign project work to a saved Team agent. Preview the approved inputs, hand the recorded delivery to another agent, and accept or return the result from Agent work. Database revision `0083` keeps assignments, attempts, and decisions available after reopening.

## 1.0.47

- Select a claim on the project map to read its details and review queue alongside the canvas. Open **Global map** to explore the existing overview of recent claims and proof relationships.

## 1.0.46

- Open Workbench on a project map with a project-only sidebar. Select claims in place, drag them to arrange the map, save research links, and open the selected proof with a separate action. Related research commands share one menu.

## 1.0.45

- Open Chats by employee, switch between their named tasks, and see which tasks are waiting for a reply or need attention. Follow-up messages use the employee's saved connection. Drafts stay with their task while switching in Chats.

## 1.0.44

- Create and edit named local agent profiles in Team using existing model connections. Profiles reopen in their own project with their saved identity and instructions.

## 1.0.43

- Use consistent heading, message, control and status text sizes across Workbench, Chats and Proof activity. Keep graph modes and long labels visible when the side panels narrow the canvas.

## 1.0.42

- Open registered local projects from the Mac Workbench sidebar and restore each project's selected graph node when switching back.

## 1.0.41

- Send chats and queue eligible proof notes with Enter or one click, keep Shift+Enter for new lines, and see sending, waiting and recorded delivery status.

## 1.0.40

- Reopen approved research questions and look up related work in the current project before preparing conjectures.

## 1.0.39

- Make the intake response format explicit so connected models can produce reviewable drafts.

## 1.0.38

- Show when a selected Claude Code model is unavailable for the configured account.

## 1.0.37

- Save and reopen private proof-note drafts for individual nodes, including while delivery is blocked.

## 1.0.36

- Review the approved basis and compare and confirm saved conjectures in Workbench.

## 1.0.35

- Return to the selected graph node from Review and open Settings or Help from the rail menu.

## 1.0.34

- Update the web development tools to address reported advisories.

## 1.0.33

- Propose and review a premise in Workbench, with explicit confirmation of a separate revised claim.

## 1.0.32

- Verify scoped local lemma plans in Workbench and show checked lemmas in the proof graph.

## 1.0.31

- Record repository handover verification and align guidance on candidate versions.

## 1.0.30

- Configure scheduled dependency updates for Python, the web interface, and GitHub Actions.

## 1.0.29

- Show whether each proof note is waiting, blocked, stale, or included in a proof attempt.

## 1.0.28

- Keep newly added proof goals on the active project canvas.

## 1.0.27

- Manage model connections from Workbench and Chats without losing the current draft or conversation.

## 1.0.26

- Show open issues in urgency and pickup order on the task board.

## 1.0.25

- Check the next package version against main before merging.

## 1.0.24

- Choose a specific Codex or Claude Code model in Team. Direct model conversations
  work in Chats before the first claim and in the graph beside the selected node.
- Send messages directly from a shared Workbench and Chats composer. Pick a
  model in the app, inspect request details when needed, and resume conversations
  when reopening the workspace.
- Browse conversations beside their message history, with a fixed input area.
  Team groups model connections, recorded activity, jobs, runtimes and usage.
  Both views use neutral gray workbench surfaces.
- Leave a node-specific draft in Proof activity. On database revision `0081`,
  release an exact public note for a later authorized Codex proof task and
  see the attempt that received it.
- Use **Back up and upgrade** in Proof activity to enable Team Codex guidance
  on an older Mac project after verifying its archive. Selected navigation
  rows and proof activity tabs use a flat gray background.
- Use a compact icon rail with keyboard and hover labels. Claim and section
  lists remain in the sidebar.
- Expand a Claims card in place, keep long graph labels inside their nodes, and
  see the recorded Library state in both the table and inspector.
- Drag the corner of a proof graph node to resize it horizontally and vertically.
- Screen readers can follow graph nodes to the inspector, read the overview
  resize range and current width, and navigate Help definitions.
- Edit an entry from the Library table or inspector and review both statements
  before confirming a new version. Frozen claims retain their original evidence.

- Add, test and remove user-selected Codex, Claude Code, OpenAI and Anthropic
  connections under Team → Runtimes. Detect installed Codex and Claude Code commands
  and reuse their existing logins. Store direct API keys in the macOS Keychain.
- Use a connected model to organize an explicitly reviewed public excerpt
  and save the result for the existing intake review.
- Authorize a selected connection for bounded proof work on a released
  Lean scope. Review the model and its reported usage alongside local verification.

## 1.0.23

- Document repository layout, task branch retirement, and issue pickup by urgency.

## 1.0.22

- Open a default Trellin library on first launch and keep new managed projects
  together under the user's application support directory.
- Move the library from the Mac app's Storage settings after confirming the
  destination and checking the copied files and database bindings. Keep the
  original copy available for recovery and leave external projects in place.

## 1.0.21

- Preview a project or selected claims and export a printable HTML and
  editable Markdown handoff from the same confirmed snapshot.
- Find the latest checksum-verified project backup through the existing
  backup and restore flow.

## 1.0.20

- Show the installed version in Trellin and offer a manual stable-release
  check. Optional daily checks share one setting across workspaces and
  stay off until enabled. Read release notes from the update notice.

## 1.0.19

- Introduce the Trellin workbench with English and Chinese getting-started
  pages, annotated proof-graph screenshots, and source installation links.

## 1.0.18

- Answer formalization questions in Trellin, prepare and inspect the exact
  revised Lean statement, and confirm it before moving on. Saved answers
  and proposals stay available after reopening the workspace.

## 1.0.17

- Add a documented v1 claim-list endpoint and generated types while keeping
  the previous claim list available. Versioned claim reads include a request
  ID and a log entry with route, status and duration.

## 1.0.16

- Attribute remaining human research decisions and policy records to the
  authenticated local researcher. The legacy review route also resolves the
  signed-in user after upgrade and accepts its prior payload.
- Database revision `0077` follows `0076` and preserves historical authorship.

## 1.0.15

- Update workbench views for clarifications, agent conversations and other
  committed workspace changes. While the complete stream is connected, the
  views update from events. Periodic refresh resumes during interruptions.

## 1.0.14

- Record clarification, agent activity, intake, library and other committed
  workspace changes in the existing resumable event stream.
- Database revision `0076` follows `0075`. Existing records and event cursors
  carry forward through the migration.

## 1.0.13

- Refresh open research views for confirmed scopes, withdrawals and proof task
  changes, and replay the same updates after reconnecting.

## 1.0.12

- Stream committed confirmations, withdrawals, proof task state and checked
  evidence from the workspace database, including work started from the CLI.

## 1.0.11

- Refresh open workbench views when evidence reviews are committed and replay
  missed review events after a connection interruption.

## 1.0.10

- Record new evidence reviews in the database transaction and expose a local
  event stream that resumes after the last received event.

## 1.0.9

- Record a stable local researcher ID on new approval records. The versioned
  workbench review endpoint resolves identity from the selected workspace and
  returns the original decision on a repeated request.

## 1.0.8

- Save stable claim and proof-node references in PostgreSQL. Renamed prefixes
  keep resolving to the original records, and activity displays recorded model
  reasoning effort.

## 1.0.7

- In Trellin, authorize proof work on a confirmed Lean scope, see its recorded
  progress and verification result, and stop the selected task.

## 1.0.6

- CI checks for new reverse imports between entry points and shared workflows.

## 1.0.5

- The full compatibility suite requires a separate installed wheel environment
  and rejects Python or package metadata inside signed Trellin builds.

## 1.0.4

- Document the release recovery drill and record a tested rollback between
  installed versions.

## 1.0.3

- Project restore checks the PostgreSQL connection format before writing to
  the target, so users can correct the configuration and retry safely.

## 1.0.2

- The Task link pull-request check uses the effective issue claim and rejects
  blocked or unclaimed work issues.

## 1.0.1

- Build and open Trellin on Apple Silicon Macs. Pick an existing research
  workspace and return to its last graph node when reopening the app.
- Trellin identifies the workspace and missing setup when a saved project
  cannot open, and offers another folder from the same window.
- Open a research folder in Trellin. On first open it sets up a `Trellin`
  subfolder with its own local PostgreSQL database.
- Trellin uses the Trellin logo for its app icon and on the screen shown while
  it opens a workspace; the workbench shows it as the browser tab icon.
- Organize selected project notes with an on-device model before the first
  claim, and enter a known Lean theorem or a target to prove by hand.

## 1.0.0

First public release of Research Multiplier, a local workspace for AI-assisted
theoretical research.

- Choose a research workspace, record an offline research brief, and replay
  supported deterministic checks without a model or database.
- Freeze an exact research statement and its approved basis. Use Lean 4.19.0
  and Mathlib to check structured proofs, `.lean` source files, or Lake
  declarations against the confirmed scope and record their actual dependencies.
- Save verified working lemmas, reuse applicable proofs within a workspace,
  and mark downstream evidence for recheck when an input is withdrawn.
- Advance supported proof routes under a budget with optional model adapters.
  Search local Formalpedia snapshots, use the research inbox, and resume work
  from the recorded checkpoint.
- Follow the separate first-proof walkthrough from installation through
  confirmation, verification, replay, and withdrawal.
- Open a local proof workbench (`workbench`) to inspect the dependency graph,
  exact Lean statements, open obligations, the impact of withdrawing an
  assumption, and live model activity, and to leave guidance for models. A
  side bar opens the review inbox (approve or return results), claims, the
  theorem library, model conversations, team runtimes and jobs, and
  automation policies. The interface is in English with a complete Chinese
  translation, chosen in Settings.
- `init-workspace` and `setup` write an `AGENTS.md` guide for coding agents into
  each research workspace.
- Setup can initialize a local PostgreSQL project through a Unix socket.
- Licensed under the Apache License 2.0. Contributions are accepted under the
  Developer Certificate of Origin; the project name and logo follow
  `TRADEMARKS.md`.
