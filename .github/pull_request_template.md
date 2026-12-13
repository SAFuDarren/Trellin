## What and why

<!-- What does this change do, and why? Link the issue and roadmap task, for example "P1.3". -->

Refs #

## Claim and verification

- Confirmed claim and source repository/branch
- Issue difficulty and Agent runner, exact model and effort, or human-only
- Tested commit SHA
- Verification command and result for each changed acceptance criterion
- Remaining work or environment limits

## Decisions and contracts

<!-- Cite the architecture decisions this follows (for example A2, B4) and any interface contract it touches. -->

## Change checklist

Tick each item or say why it does not apply. See docs/engineering.md#change-checklist.

- [ ] Follows the settled decisions it touches (numbers cited above).
- [ ] Does not build on an open question (docs/architecture.md, section G).
- [ ] Business logic is in a workflow function, not a CLI or HTTP handler (A2).
- [ ] Schema changes are a new forward-only migration that upgrades from the previous release.
- [ ] Writes record the user and append an event (B4, B5; after P1).
- [ ] Data leaving the workspace is authorized and recorded (D4).
- [ ] OpenAPI document and generated types are updated (D1; after P1.2).
- [ ] User-facing strings are in the English and Chinese catalogs (E6).
- [ ] Does this change replace an existing entry or block? If yes, which one did you remove?
- [ ] Tests cover the change in the right lane, and CI passes.
- [ ] Changes under `web/src/styles` or `web/src/ui` include reviewed visual snapshot updates or a reason no snapshots changed.
- [ ] User docs are updated in English and Chinese, including both quickstarts if first use changed.
- [ ] `research_multiplier/agent_guide.md` is updated if commands, decisions, model or network use changed.
- [ ] `changes/<issue>.md` describes the change (optional front matter `bump: minor|major`; do not edit `pyproject.toml` version, `PACKAGE_VERSION`, or `CHANGELOG.md` directly).
- [ ] No secrets, connection strings or research content in logs, URLs or fixtures.
- [ ] Nothing from my machine in files, screenshots, this description or commits: no local paths, personal email or private project details (`python scripts/check_privacy.py --tracked`; sign off with the GitHub noreply address).
- [ ] Every commit is signed off (`git commit -s`).
