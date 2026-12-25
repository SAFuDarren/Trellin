# Engineering and project management

English · [简体中文](engineering.zh-CN.md)

How the project is built, changed, released and run as an open community project. Three documents work together:

| Document | Answers |
| --- | --- |
| [Architecture decisions](architecture.md) | What we build and why. Numbered decisions and open questions |
| [Roadmap](roadmap.md) | In what order, and how we know a task is done |
| [Interface contracts](interfaces.md) | The conventions and contracts others build against: API, events, plugins, MCP, workers, CLI |
| This document | How we work: languages, tools, process, community, releases |

When these documents disagree, the architecture decisions win; fix the other document in the same pull request.

---

## Repository layout

Use the current layout below when placing new files. Keep the root for project-wide entry points, contributor and license files, and shared tooling, packaging and release configuration. Put component-specific files in the directory that owns them. Update both language versions of this table when a directory changes purpose.

| Path | Contents | Language |
| --- | --- | --- |
| `research_multiplier/` | Python package: CLI, workflows, storage, policy, models, plugins shipped with the core, workbench server | Python |
| `research_multiplier/storage/`, `research_multiplier/migrations/` | Persistence code, Alembic revisions and the SQL they apply | Python, SQL |
| `research_multiplier/schemas/` | Machine-readable schemas for records and interfaces | JSON |
| `research_multiplier/workbench/app/` | Git-ignored Vite bundle built from `web/` before packaging the Workbench | Generated |
| `research_multiplier/*/_pinned/`, `research_multiplier/_compat/` | Exact verifier and adapter sources behind recorded fingerprints (B7) | Python |
| `lean/` | Generic Lean support and pinned Lean and Mathlib configuration | Lean |
| `web/` | React source under `src/`, browser tests under `e2e/`, frontend configuration and lockfile | TypeScript |
| `desktop/macos/` | App sources and resources, build and packaging tools, and native tests | Swift, shell |
| `brand/` | Product artwork and usage guidance | SVG, PNG, Markdown |
| `tests/` | Offline, PostgreSQL and Lean tests, the versioned `compat_validation/` suite, and small synthetic fixtures | Python |
| `scripts/`, `.github/` | Maintainer automation, CI workflows, and issue and PR templates | Python, YAML |
| `docs/` | User and engineering guides indexed in `docs/README.md`, reviewed images in `docs/images/`, and dated project audit summaries in `docs/audits/` | Markdown, images |

Keep real research projects, runnable public examples and documentation demos, personal skills, agent memory and raw audit materials in separate directories outside the software checkout. Keep test output, logs, screenshots produced by runs, database dumps, external validation bundles, and wheel or source distribution output outside it too. Use a disposable workspace and database for each test lane and a temporary output directory such as `RUNNER_TEMP` in CI. A local dependency environment or cache may stay in the worktree if Git ignores it. Review the paths in the PR diff before sending it.

---

## Languages and tooling

| Language | Used for | Version policy | Format and lint | Types | Tests |
| --- | --- | --- | --- | --- | --- |
| Python | Kernel, workflows, CLI, server, workers, plugin SDK | Support the Python versions in the CI matrix (currently 3.10 and 3.14); raising the minimum is a release note item | ruff | pyright: basic for the package, strict for new kernel modules | pytest |
| SQL (PostgreSQL) | Schema, invariants, security-barrier views, functions | The PostgreSQL major versions in the CI matrix, with pgvector | Reviewed in pull requests; naming rules below | Constraints and functions | `postgres` lane |
| TypeScript | React interface | Node LTS pinned in `.nvmrc` and the `packageManager` field; pnpm with a committed lockfile | ESLint, Stylelint and Prettier | `strict` tsconfig; API types generated from OpenAPI | Vitest and Playwright |
| Lean | Generic verifier support | Lean 4.19.0 and the pinned Mathlib; upgrade only as a dedicated change (below) | Lean conventions | Lean | `lean` lane |
| Plugin languages | Verifiers and tools outside the core | Declared in each plugin manifest | The plugin's own | The plugin's own | Plugin conformance suite |
| Shell, YAML | CI and deployment glue | — | shellcheck for scripts | — | Exercised by CI |

Rules by language:

- **Python**
  - The base install keeps zero runtime dependencies. Features that need packages go into extras such as `postgres`.
  - Use the development install in AGENTS. P0.3 introduces a committed `uv.lock`.
  - Never edit code under `_pinned/` that has produced recorded evidence. Add a new pinned version instead (B7).
  - Prefer Python over shell for scripts, because CI also runs on Windows.
- **SQL and migrations**
  - Migrations are forward-only. `downgrade()` raises and points to a backup restore; this is already the practice.
  - Never edit a migration that has been merged.
  - Each migration has one purpose and states it in its docstring.
  - After P2.1, no new domain `kind IN (...)` lists and no `'lean-core'` literals in kernel objects (B3, A3).
  - After P3.1, every new workspace-owned table needs a workspace ID column and a row-level security policy, both written in the same migration (D5).
  - Kernel objects live in the kernel schema, plugin objects in the plugin's schema (B6).
- **TypeScript and React**
  - No inline scripts or styles, and no external hosts, so the server's CSP stays strict.
  - Every user-facing string comes from message catalogs: English default, Chinese provided (E6).
  - API access only through the generated client. Never hand-write response types.
  - Server data is fetched and cached with TanStack Query; local interface state stays in components.
  - Accessibility target: WCAG 2.1 AA.
  - Use the interaction tokens in [`foundation.css`](../web/src/styles/foundation.css). Give each independently visible action area at most one filled `.button.primary`. Use outlined `.button` controls for secondary actions and quiet text or icon controls for tertiary actions. When a confirmation step opens within an area, it takes the primary emphasis.
  - Keep page, section, and card headings at 22, 16, and 14 px using the workbench type tokens. Reserve the Navy accent for selection, focus, primary actions, and running states. Use the theme-specific accent and foreground tokens together, and give tinted selection a solid accent indicator.
- **Lean**
  - A Lean or Mathlib upgrade is its own pull request. It records the new versions and runs the `lean` lane and the release regressions. It follows the existing upgrade path (`lean-reset-after-upgrade`, regression replay), and evidence from the old version is preserved, not rewritten.
- **Plugins**
  - Any language. A plugin must ship a manifest and pass the conformance suite (C1–C3).

### Web interface rules

**Design for researchers by default (E5, E6).** Walk through the task from its usual entry point. Use familiar research terms in both languages. Make the current state, next action and consequences clear. Keep IDs, logs and diagnostics available in details.

In the PR, include the checks below that apply to the change.

- **Visual hierarchy.** Check alignment, spacing and legibility with realistic content. In a conversation, pair the Agent's avatar with its name so the speaker stays clear even when an image is missing. Check long names and distinguish the Agent from the model it uses.
- **Interaction and recovery.** Exercise loading, empty, successful and failed states as applicable. Explain what was saved and how to recover. For example, after a failed send, keep the draft and show whether the message reached the server or its status is unknown.
- **Performance.** For changes to loading or rendering, compare request counts and time to usable content on the same fixture before and after. State what you measured and how to repeat it. Check [existing performance targets](#cross-cutting-considerations) when affected, including initial JavaScript size after gzip.
- **Authorization and retries (B4, B5, D4).** Check write permissions on the server. Before authorizing an external call, show the scope, recipient and material to be sent. Test that missing or revoked permission prevents the write or send. Verify that retrying the same request cannot duplicate a decision or model call.

When reviewing the Workbench, check the rules that lint and tests do not yet cover. Match walkthrough findings to the causes below. Add a reproduction and the missing acceptance case to the issue for that cause ([#230](https://github.com/SAFuDarren/Trellin/issues/230)).

| Recurring problem | Rule | What to verify |
| --- | --- | --- |
| Inconsistent controls and layers ([#225](https://github.com/SAFuDarren/Trellin/issues/225), [#226](https://github.com/SAFuDarren/Trellin/issues/226)) | Use only design tokens for colour, type, radius and layering. Reuse shared controls. As primitives move into `ui/`, use those exclusively. Keep new variants out of individual pages. | Review the changed states in both themes. Distinguish selected, focused, running and disabled states by more than colour. |
| Conflicting gestures ([#223](https://github.com/SAFuDarren/Trellin/issues/223)) | Only [`web/src/canvas/`](../web/src/canvas/) handles camera math, wheel/pinch listeners, and the shared interaction state machine (`idle`, `panning`, `dragging`, `linking`, `linkSelected`); ESLint enforces this via `interface-eslint.mjs`. Keep the map and proof graph consistent as their handlers converge. Give every interaction a keyboard path and define what Escape does. | Test pointer and keyboard activation, cancellation and focus return. |
| Cards move on language change ([#224](https://github.com/SAFuDarren/Trellin/issues/224)) | Base ordering and layout on recorded order, codes and stable IDs. Keep translated labels out of sort and placement keys. | Compare the same fixture in English and Chinese. |
| Conflicting counts and duplicate entries ([#282](https://github.com/SAFuDarren/Trellin/issues/282), [#271](https://github.com/SAFuDarren/Trellin/issues/271)) | In [`shell/`](../web/src/shell/), use `spaces.ts` for destinations, `workspaceActivity.ts` for work counts and `workDescriptions.ts` for job descriptions. Share one glyph, colour and translated label per status. Remove the old entry or block when replacing it. | Compare navigation, search and the destination with the same records. Name the removed entry in the PR. |
| Premature success ([#229](https://github.com/SAFuDarren/Trellin/issues/229)) | Only local, reversible edits may update optimistically. Offer Undo, roll back and report failures, then refresh when the request finishes. For recorded approvals, returns and confirmations, wait for the server and show the receipt (B4, B7). | Exercise success, failure and Undo. Verify recorded decisions offer View only. |
| API drift ([#228](https://github.com/SAFuDarren/Trellin/issues/228)) | Generate response types from the [OpenAPI contract](../research_multiplier/schemas/workbench.openapi.json). Extend coverage for missing routes through contract review (D1). | Run `pnpm --dir web typecheck` to check generated types for declared routes. |
| Clipping and overlap ([#227](https://github.com/SAFuDarren/Trellin/issues/227), [#283](https://github.com/SAFuDarren/Trellin/issues/283)) | Exercise changed screens in the [layout sweep](../web/e2e/layout-sweep.spec.ts). Include subroutes and states that need extra setup. | In the PR's Interface section, link synthetic screenshots or reviewed [snapshot](../web/e2e/visual-baselines.spec.ts) updates in light and dark at 1440 and 640 px. |

**Checks for new code.** Run `pnpm --dir web lint`. Stylelint checks CSS colours, font sizes, radii and stacking levels. Define theme tokens on the root in `foundation.css` or `workbench.css`. ESLint checks native buttons, selects and popovers outside `src/ui/`, and wheel listeners and camera coordinate arithmetic outside `src/canvas/`. Reuse [FloatingControls](../web/src/components/FloatingControls.tsx) for menus, pickers and popovers. If a control needs native behaviour that a shared primitive cannot provide, explain it immediately before the element with `/* trellin-native: reason */`.

Run `pnpm --dir web typecheck` with Python 3.10+ available. It checks dispatched methods and paths against OpenAPI, checks success response schemas and compares generated types. For new dispatch patterns, extend the route check and its offline tests. The Web maintainers track [existing violations](../web/scripts/interface-legacy.json) under #223, #225 and #226 and [undocumented operations](../web/scripts/legacy-api-routes.txt) under #228. Reduce the matching entry when migrating code. CI rejects new violations and unused allowances. Reviewers check that neither list grows.

### Where each new piece of code goes

| If you are adding… | Write it in | Because |
| --- | --- | --- |
| A research rule, record type or query | Python workflow function plus SQL | One implementation for the CLI and the API (A2); invariants in the database (B6) |
| A screen or interaction | TypeScript/React in `web/` | E1 |
| A verifier or domain checker | A plugin, in whichever language suits the domain | C1 |
| A tool for external agents | An MCP tool calling existing workflows | C4 |
| A separate high-concurrency component | Discuss first; Go or another language only with a recorded decision | E1 |

---

## Development workflow

1. **Issue first.** Every non-trivial change starts from a GitHub issue that states the problem, the acceptance criteria and the decision numbers involved. Small fixes may go straight to a pull request.
2. **Branch.** For a tracked task, use the claimed branch name `type/issue-short-topic`, for example `feat/12-event-log`. Never commit directly to `main`.
3. **Commits.** Use Conventional Commits: `type(scope): summary`.
   - Types: `feat`, `fix`, `docs`, `refactor`, `test`, `build`, `ci`, `chore`.
   - The scope is a layer or area, for example `kernel`, `lean`, `web` or `migrations`.
   - Keep each commit to one purpose.
4. **Pull request.** Fill in the template and the change checklist. The owner reviews submissions from other contributors and checks the evidence for their own PRs.
5. **Merge.** Only the GitHub repository owner squash-merges upstream PRs, including their own, after every required check passes. Keep the Conventional Commit title.
6. **Decisions.** If a change needs a new architectural decision, or a change to a settled one, update `architecture.md` and `architecture.zh-CN.md` in the same pull request.
   - Give the decision the next number in its section.
   - When replacing a decision, mark the old one "superseded by X" instead of deleting it.
   - Open questions are answered only by the maintainer.

### Change checklist

Every pull request confirms each item, or says why it does not apply:

- [ ] The change follows the settled decisions it touches; cite the numbers.
- [ ] It does not build on an open question (`architecture.md`, section G).
- [ ] Business logic is in a workflow function, not in a CLI or HTTP handler (A2).
- [ ] Schema changes are a new forward-only migration. It upgrades from the previous release and keeps the required invariants and policies.
- [ ] Every write records the user and appends its event (B4, B5; after P1).
- [ ] Data leaving the workspace is authorized and recorded (D4).
- [ ] The OpenAPI document and the generated TypeScript types are updated (D1; after P1.2).
- [ ] All user-facing strings are in the English and Chinese catalogs (E6).
- [ ] Tests cover the change in the right lane, and CI passes.
- [ ] User docs are updated in English and Chinese; both quickstarts are updated if first use changed.
- [ ] `research_multiplier/agent_guide.md` is updated if commands, decisions, model use or network use changed.
- [ ] `changes/<issue>.md` describes the change (optional front matter `bump: minor|major`; do not edit version markers or `CHANGELOG.md` directly).
- [ ] No secrets, connection strings or research content appear in logs, URLs or test fixtures.
- [ ] Nothing from a contributor's machine appears in files, screenshots, the PR text or commits: no local paths, personal emails or private project details. `python scripts/check_privacy.py --tracked` passes.

## Keep local information out of the public repository

This repository and its issues, pull requests and comments are public. Contributors try Trellin on their own machines and often with their own research. **Nothing from a contributor's machine may reach the repository or its records.** A leak cannot be fully undone: GitHub keeps edit history, forks and caches.

Never publish, in tracked files, fixtures, screenshots, issue or PR text, comments or commit messages:

- local paths, user names, host names, temporary directories or trial build locations;
- personal email addresses. Set `git config user.email` to your GitHub noreply address, and use it in `Signed-off-by` lines;
- the names, statements, definitions, references or collaborators of a private research project, or screenshots of real data;
- credentials, connection strings or research content (see the change checklist).

Write a generic reproduction instead, on the synthetic fixtures (`tests/fixtures/`), for example "targets with Mathlib-backed propositions" or "a corollary that follows from a theorem". If a finding came from your own project, say "found while using a real project" and nothing more.

Check text before publishing it, and check the tree before committing:

```sh
python scripts/check_privacy.py issue.md          # an issue, PR description or comment draft
python scripts/check_privacy.py --tracked         # every tracked text file
python scripts/check_privacy.py --pr NUMBER       # a PR's text, comments, commit messages and identities
```

Keep your own private terms (project, paper or collaborator names) in `~/.config/research-multiplier/private-terms.txt`, or in the file named by `RM_PRIVATE_TERMS_FILE`, one per line. They are never committed. The offline test `tests/offline/test_privacy_check.py` scans every tracked file in CI. The [owner merge preflight](#owner-merge-preflight) refuses a PR whose text, comments, commit messages or identities fail the scan. If something private was published, rewrite it at once, delete the old revisions from the GitHub edit history, and open an incident review.

---

## Issues and planning

All tasks, bugs and milestones are tracked in **GitHub Issues** and a **GitHub Project** board.

- **Milestones** use the names of roadmap phases. A roadmap task becomes one issue or an epic with sub-issues. Keep existing roadmap task numbers, such as `P1.3`, for references.
- **Labels by scope and type** include `layer:kernel`, `layer:plugin`, `layer:collab`, `layer:ai`, `layer:entry`, `area:web`, `area:migrations`, `area:lean`, `area:docs`, `type:bug`, `type:feature`, `type:refactor`, `type:docs`, `type:chore` and `type:incident`. Use `needs-decision` for work blocked on an open question. Use `good first issue` and `help wanted` to invite contributions.
- **Priority.** Give each open issue one urgency label and pick up actionable work in this order: `priority:p0` for critical blockers that need immediate attention, `priority:p1` for urgent work in the current batch, `priority:p2` for work after higher priorities, and `priority:p3` for the lower-urgency backlog. At each priority, review and record existing results first, then claim the oldest eligible issue. Record a blocker and its dependency on the issue before moving to the next actionable item. Record the reason when changing an issue's priority. See the [GitHub queues](https://github.com/SAFuDarren/Trellin/issues/112#github-queues).
- **Board columns** progress from Triage to Ready, In progress, In review and Done. Use `status:triage` when scope, a dependency or a decision still needs clarification. Use `status:ready` when acceptance criteria, dependencies and [model and environment fit](#difficulty-and-model-fit) are clear. The claim comment and `status:in-progress` track ownership. Add `status:in-review` when a reviewable PR is open and retain any active claim. See [parallel work](#parallel-work).
- **Triage:** the maintainer reviews new issues weekly, applies labels, assigns a milestone or closes them, and links any decision that blocks them.
- **Roadmap upkeep:** when a task is added, split or reordered, update `roadmap.md` and `roadmap.zh-CN.md` together with the issues. Progress is tracked in the issues, not the roadmap; see [keeping status and records current](#keeping-status-and-records-current).

---

## Versioning and compatibility

Version 1.0.0 is the first public release. By default, a release cut takes one patch increment for its pending changes, for example `1.0.22` → `1.0.23`. A maintainer-approved feature milestone takes the next minor version and resets the patch. An approved major milestone that opens the next generation, or a breaking change to the package's public behavior, takes the next major version and resets the minor and patch. Package version increments, tag creation, and release publication are separate actions.

Use the static `[project].version` in [pyproject.toml](../pyproject.toml) as the package version source and keep [the compatibility suite's version marker](../tests/compat_validation/PACKAGE_VERSION) aligned with it. Preserve its [original provenance](../tests/compat_validation/PROVENANCE.md) and archived baseline. Pull requests do **not** edit `[project].version`, `PACKAGE_VERSION`, or `CHANGELOG.md` directly; instead, each task PR adds one `changes/<issue>.md` file (with optional YAML front matter `bump: minor` or `bump: major`; default `patch`) and merges in a single CI pass via `scripts/review_merge.py PR --head FULL_REVIEWED_SHA --merge`. Pending `changes/<issue>.md` files accumulate on `main` until the [release cut](#owner-merge-preflight) updates both version markers and the changelog. The required release regressions verify the marker against the installed wheel.

Each public interface also carries its own version.

| Interface | Version marker | Rule |
| --- | --- | --- |
| Python package and CLI | Package version (semver) | A breaking change raises the major version and is announced in the changelog |
| HTTP API | Path prefix `/api/v1` | Additive changes stay in v1; a breaking change adds v2 and keeps v1 for at least one minor release |
| Plugin protocol | `protocol_version` in requests and manifests | The runner supports the current and previous protocol versions |
| Event payloads | `schema_version` per event type | Consumers ignore unknown fields; changing a field's meaning means a new version |
| Database schema | Alembic head revision | Forward-only; every release documents its predecessor revision |
| Verifiers | Name, version, source fingerprint | Evidence stays tied to the exact verifier that produced it (B7) |

New interfaces may be marked *experimental* in the docs. Experimental interfaces can change in a minor release, but the change must be listed in the changelog.

Deprecations warn for at least one minor release before removal.

---

## Testing strategy

| Lane | Needs | Runs | Covers |
| --- | --- | --- | --- |
| `offline` | Python only | Every pull request | CLI parsing, offline briefs, replay, pure logic, server request validation |
| `postgres` | Disposable PostgreSQL with pgvector | PRs with `full=true`, pushes to main, scheduled and manual Checks runs | Migrations from empty and from the previous release, invariants, workflows, API routes, row-level security (after P3.1) |
| `lean` | Pinned Lean and Mathlib | PRs with `lean=true`, pushes to main, scheduled and manual Checks runs | Lean verification, replay, upgrade paths |
| `web` | Node | Every pull request | Vitest units and Playwright flows via `pnpm --dir web e2e` with a dedicated fixture server. The [layout sweep](../web/e2e/layout-sweep.spec.ts) checks scrolling, clipping, canvas bounds, link buttons and target sizes at three window sizes in both themes. It visits the root of each `SECTIONS` entry. Add subroutes and other states explicitly to `SCREENS`. |
| `plugins` | Per-plugin environments | Every pull request touching the runner or plugins | Conformance suite for reference plugins |
| package smoke | Built wheel on Linux, macOS and Windows | Every pull request | Build the Vite bundle before the wheel. Exercise first-use commands and load the installed Workbench page, JavaScript and CSS over HTTP |

Rules:

- Tests never touch a real research workspace or database. Use temporary workspaces and disposable databases.
- Fixtures contain no real research content and no credentials.
- A bug fix includes a test that fails before the fix.

---

## Engineering audits

At the end of every roadmap phase, run the engineering maturity audit with the maintainer-provided rubric kept outside the checkout. It scores 12 dimensions × 4 checks from repository evidence, runs or records six stress tests, and writes a record to [docs/audits](audits/README.md). Findings get permanent IDs. Each one becomes a roadmap task or issue, and the next audit reports its status. Use the trend between audits, not the absolute score, to decide where to invest.

## Parallel work

Several people and coding agents may work on the repository at once. The rules below keep their work from colliding; `AGENTS.md` carries the short version that every agent reads.

**Assigning work**
- Use your own GitHub identity. Contributors push to their own forks and open PRs against upstream `main`. Keep owner credentials out of Agent runtimes. The owner holds upstream write access and applies the same required checks to owner-authored and contributor PRs. See the [live GitHub rules](https://github.com/SAFuDarren/Trellin/rules).
- Request a claim on a Ready issue. Include GitHub login, fork, branch, scope, actual model and effort or human-only work, and verification tools. The owner adds the [Agent fit section](https://github.com/SAFuDarren/Trellin/issues/153), runs `python scripts/tasks.py ready ISSUE` and confirms the claim. `tasks.py audit-fit` lists missing or invalid fit on active work.

  From an upstream checkout, the owner records the confirmed fork request and scope.

  ```sh
  python scripts/tasks.py claim 123 --agent contributor-web --branch fix/123-short-topic \
    --repository contributor/Trellin --contributor contributor --scope web/src \
    --runner Codex --model gpt-6.2-sol --effort medium --environment "locked Node and Chromium"
  ```
- Keep one active issue per worker. Use the claim command's `--human` for physical work and `--fit-exception` for an explicit owner exception with its evidence. Retry the same claim or release after an interrupted label update. Only the recorded claim decides ownership.
- Use `python scripts/tasks.py board` in an upstream checkout for holders, branches and linked PRs. Claims older than 48 hours need a progress review. The owner records releases and resolves conflicting requests.
- Use the [issue closing rules](#closing-issues) for PR links. Task link verifies the PR author, source repository and branch against the owner-confirmed fork claim. A trivial PR without a task uses the owner-assigned `no-issue` label.
- Keep the claim through review. For a handoff, post the tested SHA, evidence, remaining work and next verification command before `tasks.py release`. Record scope or model changes before continuing.

**Isolation**
- One task, one branch from upstream `main`, one git worktree. Nobody edits another worker's branch or worktree.
- Local resources are per worker:
  - each test database gets a unique name;
  - servers start on `--port 0` or a checked free port;
  - case copies, logs and build output stay at a temporary location outside the source tree, following [repository layout](#repository-layout).

**Hot spots that conflict easily**

| Hot spot | Rule | Enforced by |
| --- | --- | --- |
| Alembic migrations | Maintainer approval. Number the revision when the PR opens; renumber and fix `down_revision` if `main` moved | `tests/offline/test_migrations.py` (unique revisions, a single head, numbering matches file names) |
| Built interface `research_multiplier/workbench/app/` | Build from source with `pnpm --dir web build` before packaging. Git ignores the output | Web CI job & `.gitignore` |
| Generated API types (after P1.2) | Regenerate after every rebase | CI diff check (P1.2) |
| Translation catalogs | Keep both sides' keys on conflict | Catalog parity test |
| Architecture decisions, interface contracts, schemas | Changed only in their own PR, approved by the maintainer | CODEOWNERS review routing and the owner's merge decision |

#### Integration

- Add one release note file at `changes/<issue>.md` (with optional YAML front matter `bump: minor` or `bump: major` for an approved release increment), leave `[project].version`, `PACKAGE_VERSION`, and `CHANGELOG.md` untouched, and push the task branch. Submit from the clean branch with `python scripts/submit_pr.py --repo OWNER/REPO --title TITLE --body-file PR.md`. A fork supplies `--head-repo CONTRIBUTOR/FORK`.
- The command checks current main, the pushed head, the `changes/<issue>.md` release note, and the linked claim. If the create response is uncertain, rerun the same command to read back the existing PR. Parallel PRs opened from the same main write separate `changes/<issue>.md` files and never conflict on version markers or `CHANGELOG.md`.
- Define the complete outcome by the claimed issue's acceptance criteria. Keep related steps on the task branch until the outcome works through its normal entry. Use focused checks during implementation. Before opening the review PR, exercise the completed outcome and include its implementation, tests and affected documentation together. When a larger issue has several outcomes that deliver independent value, give each its own acceptance criteria and linked task.
- Exercise full signed Mac first-use and upgrade flows for a usable release candidate and for issues that affect those paths. For routine changes, verify the affected behavior through the relevant test lane.
- Squash-merge with a Conventional Commit title.
- Issues found outside the task become new issues, not extra changes in the branch.

#### Owner merge preflight

Contributors prepare changes in parallel with per-PR `changes/<issue>.md` files. The owner merges each reviewed PR in a single CI pass without manual version renumbering, `CHANGELOG.md` conflict resolution, or a mandatory second stamp-CI round.

From a clean checkout of current upstream `main`, the owner reviews the diff and checks the exact commit with `python scripts/review_merge.py PR --head FULL_REVIEWED_SHA`. Once CI passes on that reviewed commit, run `python scripts/review_merge.py PR --head FULL_REVIEWED_SHA --merge` to verify the reviewed head, required checks, privacy, change file, and active claim, and apply the squash merge directly. The existing GitHub rules apply to the merge request without bypasses.

When cutting a release, run `python scripts/check_package_version.py --cut-release --branch chore/release-cut` to fold all pending `changes/<issue>.md` files on `main` into `pyproject.toml`, `tests/compat_validation/PACKAGE_VERSION`, and `CHANGELOG.md` in one signed-off release PR (`no-issue` label; `scripts/review_merge.py --stamp` remains available if a single PR needs an immediate version stamp).

Approve a first-time contribution's CI after reviewing its changed files. For the first outside merge, complete the license decision in [#24](https://github.com/SAFuDarren/Trellin/issues/24). Outside changes to workflow definitions or merge verification require separate review before using `--reviewed-workflow-changes`. Run verification from the protected checkout. The candidate is read as Git objects and metadata, while the isolated PR CI executes its tests.

For newcomer acceptance, let a contributor with a separate GitHub account take a [good first issue](https://github.com/SAFuDarren/Trellin/labels/good%20first%20issue) and follow the public guide from clone to a reviewable PR. Record the claim, signed commit, fixture result, CI approval, one review or handoff, and the contributor and owner permission outcomes in [#267](https://github.com/SAFuDarren/Trellin/issues/267). Include setup time, CI retries and active reviewer time for the delivery audit in [#23](https://github.com/SAFuDarren/Trellin/issues/23).

### Difficulty and model fit

Before marking an issue ready, record the baseline SHA, scope, prerequisites, reproduction, acceptance criteria and required verification environment. Score each dimension from 0 to 3 independently of urgency.

| Dimension | 0 | 1 | 2 | 3 |
| --- | --- | --- | --- | --- |
| Scope | Local doc or test | One component | Several related components | Cross-layer or release boundary |
| Uncertainty | Known fix | Clear reproducer | Several plausible fixes | Open contract or unclear problem |
| Impact | Trivial rollback | Local behavior | Persisted state or compatibility | Access, migration or proof integrity |
| Verification | One deterministic check | One lane | Multiple lanes or services | Native device, exact replay or migration rehearsal |
| Dependencies | None | One prerequisite | Coordinated changes | Sequenced rollout or independent approval |

The [model registry](../.github/agent-models.json) holds the benchmark, dates, floors and scores. Compare the published runner, model and effort together. Run `python scripts/model_routing.py D2`, replacing D2 with the issue level, for current eligible configurations and benchmark costs. Record the source and date with the fit decision.

| Level | Issue points |
| --- | ---: |
| D1 | 0–3 |
| D2 | 4–7 |
| D3 | 8–11 |
| D4 | 12–15 |

Cross-layer persistent-state design, native Mac acceptance and Lean replay are at least D3. Merge authority, CI trust, protected migrations and irreversible research evidence are D4. The floors guide routing. D3/D4 still require owner confirmation of scope and evidence, and D4 requires a separate verification step.

Choose the lowest-cost eligible configuration with the required skills and tools. Match Web work to React/TypeScript, keyboard checks and Playwright. Use the [offline, PostgreSQL and pinned Lean test lanes](../tests/README.md) for backend and proof changes, and the [desktop guide](desktop.md) for macOS acceptance. Review access policy against GitHub Rulesets, fork permissions and signed commits. If a configuration is unlisted, request an owner exception with task-relevant evidence. If a required tool is unavailable, hand off acceptance to someone with that environment or take a separately scoped reproduction or review. Verification evidence remains mandatory.

The [Model catalog workflow](../.github/workflows/model-catalog.yml) checks the OpenAI, Anthropic and Google catalogs daily and opens a pending score issue for each new supported ID. For a release or snapshot missing from the tracked catalogs, use the [Model score update form](https://github.com/SAFuDarren/Trellin/issues/new?template=model_score.yml) to register it. Use the title `Model score update — Provider / exact-model-id` so the catalog workflow can recognize the same request. Submit a registry PR with the model and effort, benchmark version, date, score and source. Use the existing registry until the owner merges the refreshed values. Revisit recommendations when the benchmark version changes or a configuration retires.

### Branch lifecycle and weekly inventory

Run `python scripts/tasks.py branches` from a repository checkout. The command reads live `origin` branch heads, local branches, worktrees, GitHub PRs, and held claims. Add `--json` to keep a dated snapshot. The maintainer reviews the inventory weekly and uses the issue to return stale branches and due preservation reviews to their owners.

The [Branch inventory workflow](../.github/workflows/branch-inventory.yml) updates one remote report in [#205](https://github.com/SAFuDarren/Trellin/issues/205) each week and on manual dispatch. The report lists candidates for review. Use a local checkout for the worktree and commit coverage checks.

| State | Evidence | Who acts |
| --- | --- | --- |
| Active | An open PR, an open PR using the branch as its base, or a held claim with recent progress. A new claim has 48 hours to make progress. Recent unclaimed tips and tips without a verifiable commit date are held for review. | The task owner continues the work or hands it off. |
| Ready to retire | The current tip exactly matches the final head of a merged or explicitly closed PR. No open PR depends on the branch, and the branch has no valid claim. | The owner follows the [retirement procedure](#retire-a-branch-and-worktree) on the day the task ends. The maintainer decides on unmerged work. |
| Stale | No active PR or valid claim and no commit in the last seven days, or a claim older than 48 hours with no recent commit after it was made. | The owner records what to preserve or proposes retirement. The maintainer handles unowned entries. |
| Preserved | The repository default branch or an entry in [the preservation register](preserved-branches.json). A detached or unborn checkout is held for manual review. | The named owner reviews the recorded reason on its review date. The maintainer follows up on entries due in the weekly review. |

For a registered branch, record `branch`, `reason`, `owner`, and `review_on` in YYYY-MM-DD format. Register only confirmed decisions. For a squash merge, use the recorded PR head and merge commit rather than the ancestry of the old branch tip.

The report flags dirty or unavailable worktree status, ignored files, locked or prunable worktrees, and local commits that are unreachable from the live branch heads of every configured remote. It reports unknown reachability when remote heads or local history are incomplete. The inventory reads state without fetching, pruning or removing refs. Use the separate retirement checks before taking any action.

### Retire a branch and worktree

The owner handles local checkout cleanup or arranges an explicit handoff in the issue. Record the branch, reviewed commit and remaining work there. Keep the claim while you own review follow-up. Release it on handoff or when you relinquish follow-up. GitHub settings remain a maintainer decision.

**Remove a local worktree.** Confirm which worktree and task it serves. Use `git -C "$worktree" status --short --untracked-files=all --ignored=matching` and check for pending Git operations and active users or processes. Preserve useful changes and artifacts at the recorded recovery location, then verify the commit or files can be recovered. A maintainer-authorized handoff can remove a clean, unused checkout of an open PR while the branch and claim stay in place. Run `git worktree remove "$worktree"` from another checkout.

**Retire a branch.** Keep an open task branch. After integration, use `gh pr view "$pr" --json state,headRefOid,mergeCommit,baseRefName` to verify `MERGED` and record the final reviewed head. Fetch the target and verify that the reported merge commit is in its history. A squash merge does not preserve the original head in the target history. After explicit closure without merge, record the preserved work and get the maintainer's retirement decision.

Check open PRs with `gh pr list --state open --head "$branch"` and `gh pr list --state open --base "$branch"`. With stacked changes, the dependent owner retargets to the integrated base, reapplies only that PR's commits and runs the required checks before the parent branch retires. Compare the local and live remote tips with the reviewed commit and preserve any extra work. Once the task is closed or released and the checks pass, try `git branch -d "$branch"`. Leave a refusal for the maintainer. The owner may remove a verified remote task branch after one last check for dependent PRs.

After a merge, the maintainer previews eligible upstream branches with `python scripts/retire_merged_branches.py` from a full checkout. Fetch the current upstream `main` first. Add `--protect-checkout PATH` for each other local clone with worktrees to protect. The preview confirms that the merge is reachable from current `main` and GitHub still serves the exact original tip at the PR head ref. Review external references and check with any other worker holding the branch. To retire a reviewed branch, rerun with the same protected checkouts and `--apply BRANCH`. The command rechecks eligibility and requires the exact tip in the remote deletion lease. Record the PR, original tip and merge commit in the task for recovery. The maintainer leaves GitHub's automatic head deletion disabled to retain explicit review of stacked PRs and checked-out branches.

### Stress tests

Before relying on several agents for a phase, rehearse a same-issue claim race and the independent integration of two non-overlapping changes. Verify that one claimant wins, workers use separate worktrees and test resources, and both changes pass the required checks after integration. Record the result in the [engineering audit](audits/README.md).

For the repository-only [handover exercise #9](https://github.com/SAFuDarren/Trellin/issues/9), ask the next agent to find the source, generated interface, test and output paths from `AGENTS.md`, then name what would block retirement of a task branch. Record the result in the issue.

## Keeping status and records current

Each kind of record has one home. Update it in the same pull request that changes the facts.

| Record | Single source of truth | When to update it |
| --- | --- | --- |
| Task status and results | The original GitHub issue and its milestone | Record ownership through the claim tool. [Hand off reviewable results](#hand-off-a-result) on the issue. Complete [issue closure](#closing-issues) after acceptance |
| Phase plan and exit criteria | `docs/roadmap.md` and `.zh-CN.md` | Update when the plan changes. Use the task issue for detailed acceptance criteria and progress |
| Tracking issues (for example the publication gate, #18) | The checklist in that issue | Tick an item when the PR that completes it is merged |
| Decisions and open questions | `docs/architecture.md` and `.zh-CN.md` | When a question is answered: move it from section G to the "Decided" line, add or change the numbered decision, close its `needs-decision` issue |
| Interface contracts | `docs/interfaces.md` and the schemas | Follow "Changing a contract" in that document |
| User-visible changes | `changes/<issue>.md` → `CHANGELOG.md` | Add the note in the task PR. The release cut folds pending notes into the changelog |
| Package version | `pyproject.toml` | Choose the candidate against current main using the [versioning rules](#versioning-and-compatibility), and update the compatibility marker together. Follow [Prepare a release](release.md) when publishing |
| User guides | `docs/` (both languages), both quickstarts, `research_multiplier/agent_guide.md` | Whenever a command, screen, decision, model use or network use that researchers see changes |
| Audit findings | The audit record in `docs/audits/` (never edited afterwards) | The next audit reports each finding's status. Progress happens in the issue or task the finding names |

A milestone is closed when all its issues are closed and its phase exit criteria hold.

### Hand off a result

Update the original issue when there is a result to review or test. Use a `Result and acceptance` section so the next person can find the linked PR or trial build, the exact commit or build tested, the verification evidence, and any remaining acceptance work. Refresh that section when a new result supersedes it. Keep the issue open while the remaining acceptance work is pending.

Apply `status:in-review` when a reviewable PR is open. Keep the claim while you own review follow-up. If you hand off that responsibility, record the branch, revision and remaining work in the issue before releasing the claim with the claim tool.

## Closing issues

Use one row per criterion from the original issue in the [PR template](../.github/pull_request_template.md) under **Acceptance evidence**. Give the test name or link to a reviewed snapshot or synthetic screenshot and record the result. Include evidence from earlier PRs where applicable. If any row lacks evidence, keep the issue open. The submission tool checks the task link and partial delivery reason. The owner checks the evidence.

- **Complete delivery.** Open the review PR once its claimed outcome works and start its body with `Closes #N`. The owner verifies all criteria from this PR and any linked earlier PRs before merging. GitHub closes the issue on merge. If no final PR remains, close the issue with the evidence for each criterion.
- **Partial delivery.** When a completed, independently valuable outcome needs to land before its issue can close, start the PR body with `Refs #N` and pass `--partial-reason` to `submit_pr.py` with what works and why it needs to land separately. Keep the evidence and remaining acceptance on the original issue. Relate other issues using `Related to #N`.
- **Merge and recovery.** The [owner merge command](#owner-merge-preflight) records the verified merge, finishes the matching claim and reconciles task labels. If it reports that closeout is pending, rerun the same command with the same reviewed head. It resumes closeout of the recorded merge. Use `tasks.py release` for a handoff or abandonment.
- **Not planned.** Close an issue that will not be done as "not planned", with the reason.
- **Reopen** an issue when a regression shows it was not done, and link the regression.

## CI runs

- **Every job has a time limit.** Set `timeout-minutes` at two to three times the measured usual duration. The [workflow files](../.github/workflows/) hold the active limits and Actions history gives observed timings.
- **Keep the pull request open while checks appear.** Read back the PR and exact head, then follow its Actions runs. Closing and reopening can launch a duplicate suite. The owner check recognizes an earlier cancellation only when a newer run of the same workflow passed for the current PR, head and base.

- **Long regressions run where they can matter.** Every PR checks the installed package, version marker and CLI compatibility. [Checks](../.github/workflows/checks.yml) owns the path policy for PostgreSQL and Lean. Its job summary records the decision. The required gate checks that the classifier succeeded, both flags are explicit, Lean implies PostgreSQL, and every selected lane succeeded. Changes to that policy need proof that the paths cannot affect the database or proof boundary.
- **Do not wait on a hung job.** A job that runs well past its usual time with no new log output is hung. Cancel the run (`gh run cancel ID`), read its log (`gh run view ID --log`), and either fix the cause or rerun once (`gh run rerun ID --failed`). If it hangs again, treat it as an incident (below) and fix the cause before merging.
- **Do not download what the runner already has.** Prefer tools on the runner image (for example its Google Chrome for the end-to-end tests) and pinned versions over downloads during the run.
- **Merge only on green.** Never merge with a required check pending or failed, and never disable, skip or loosen a check to make it pass. A flaky check gets an issue and a fix.
- **Pin Actions and audit Python dependencies.** Every third-party Action in [the workflow files](../.github/workflows/) is pinned to a full 40-character commit SHA (updated weekly by [Dependabot](../.github/dependabot.yml)) and verified offline by `scripts/audit_dependencies.py check-policy`. CI runs `pip-audit` against the installed package and its extras (`[dev,postgres]`) via `scripts/audit_dependencies.py audit`. Unfixed advisories fail the check unless the maintainer records a time-bounded entry (`id`, `package`, `reason`, `expires`, `owner`) in [`.github/pip-audit-ignore.json`](../.github/pip-audit-ignore.json); expired entries fail CI automatically.

## Engineering incident reviews

When something in the engineering process fails in a way that cost time or could recur (a hung or broken CI run, a broken release, a bad merge, lost work, a leaked secret), open an issue with the **Incident review** template within a day. Keep it short and blameless. This is separate from research [trust incidents](trust-incidents.md), which concern recorded verification results.

| Section | What to write |
| --- | --- |
| What happened | One or two sentences, with dates and times in UTC |
| Impact | What was delayed, broken or put at risk, and for how long |
| Detection | How it was noticed, and how it could have been noticed sooner |
| Root cause | The underlying cause, not only the trigger |
| Fix | The PR or commit that fixed it |
| Follow-up | Issues for anything that prevents a repeat: a test, a CI check, a rule in `AGENTS.md` |

Close the review when its fix is merged and every follow-up is an issue of its own. Recurring causes go into the next [engineering audit](#engineering-audits).

## Releases

Follow [Prepare a release](release.md). In addition:

- Write task release notes for users. The release cut collects them in the changelog.
- Release notes list:
  - database revisions: predecessor and new head;
  - supported Python, PostgreSQL and Lean versions;
  - interface version changes (API, plugin protocol, events);
  - deprecations.
- Docs in English and Chinese are updated before the tag.
- From P6 onward, release artifacts are signed, and SHA-256 sums are published.

---

## Open community

- **Code of conduct:** Contributor Covenant, in `CODE_OF_CONDUCT.md`.
- **Security:** `SECURITY.md` gives a private reporting channel. Fix confirmed issues before public disclosure.
- **License and sign-off:** Apache-2.0, with the Developer Certificate of Origin (E9). Every commit carries `Signed-off-by: Name <email>` (`git commit -s`), and CI rejects pull requests with unsigned commits. Review the license once more before merging the first outside pull request, because changing it afterwards needs every contributor's consent.
- **Code owners:** `CODEOWNERS` assigns reviewers per area (kernel, migrations, web, Lean, plugins). Changes to migrations, security code and `_pinned/` always need the maintainer's review.
- **Governance:** the maintainer decides open architecture questions and releases. Proposals for new decisions come as pull requests to `architecture.md`.
- **Paid extensions (if a product follows):** they live in a clearly separated directory or repository under their own license, and the Apache-2.0 core never depends on them.
- **License headers:** new source files start with an SPDX line, for example `# SPDX-License-Identifier: Apache-2.0`. Files under `_pinned/` keep their recorded bytes and are not edited to add headers (B7).
- **Name and logo:** follow [TRADEMARKS.md](../TRADEMARKS.md); forks and hosted services use their own names.
- **Third-party licenses:** new dependencies must use licenses compatible with the project's license. CI checks Python and npm dependency licenses against an allowlist. Mathlib is Apache-2.0; keep its notices.
- **Good first issues:** keep a few small, well-specified issues labelled for newcomers.

---

## Cross-cutting considerations

Check these when designing any feature:

- **Security:**
  - Credentials and connection strings never appear in logs, URLs, events or error messages.
  - The local server binds to loopback only and requires the session token.
  - Every write is authorized on the server, not only hidden in the interface.
- **Privacy:**
  - Nothing leaves a workspace without authorization (D4).
  - Telemetry, if ever added, is opt-in.
  - Logs record identifiers, not research text.
- **Reproducibility:**
  - Evidence records exact versions and hashes of everything it used (B1, B7).
  - Upgrades never rewrite past evidence.
- **Data ownership:**
  - Researchers can export a workspace's records and artifacts in documented formats.
  - Backups are restorable and tested in the `postgres` lane.
- **Internationalization:**
  - Interface text comes from catalogs (E6).
  - Dates, numbers and plurals are formatted by locale.
  - Research content is stored as entered and never machine-translated silently.
- **Accessibility:** WCAG 2.1 AA, full keyboard use, and checks in Playwright.
- **Performance:**
  - Initial interface bundle under 300 KB gzip.
  - Main pages respond in under 300 ms on the fixture database.
  - Heavy computation runs in workers or plugins, never in request handlers.
- **Platforms:**
  - The CLI and the local workbench support Linux, macOS and Windows.
  - Lean workflows support macOS and glibc Linux, as documented.
  - Group servers target Linux with Docker.
- **Cost control:** model calls respect project and workspace budgets, and limits stop dispatch instead of only warning.
- **Observability:** structured logs with request and job IDs; health endpoints for the server and workers (P3.5).
