Closes #N

<!-- Replace N with the issue number. Keep exactly one task link on the first line.
If any criterion lacks evidence, keep the issue open. For an independently useful partial delivery,
change the first line to Refs #N and pass --partial-reason to scripts/submit_pr.py.
Use Related to #N for background links. See docs/engineering.md#closing-issues. -->

## What and why

<!-- Describe the completed outcome and why it matters. Link the roadmap task if relevant. -->

## Claim and verification

- Confirmed claim and source repository/branch
- Issue difficulty and Agent runner, exact model and effort, or human-only
- Tested commit SHA
- Normal entry exercised and verification commands
- Remaining work or environment limits

## Acceptance evidence

<!-- For a closing PR, cover every issue criterion, including work delivered in earlier PRs.
Use one row per criterion. Link to a named test, reviewed snapshot or synthetic screenshot.
For a partial delivery, identify outstanding criteria and what remains to verify. -->

| Issue criterion | Test name or visual evidence | Result or remaining work |
| --- | --- | --- |
| | | |

## Interface

<!-- Keep applicable prompts, including performance and authorization for backend or native changes.
Omit this section when none apply.
See docs/engineering.md#web-interface-rules. -->

- **Researcher task.** What can a researcher now do from the usual entry point? How do they know it worked?
- **Visual hierarchy.** What identifies the actor and primary action? Link synthetic screenshots or reviewed snapshots in light and dark at 1440 and 640 px. Explain unchanged snapshots.
- **Interaction and recovery.** Which keyboard path did you test? What does Escape do and where does focus return? What survives a failure and how can the researcher continue?
- **Performance.** For loading or rendering changes, compare request counts and timings on the same fixture before and after. Include the reproduction command.
- **Authorization and retries.** Which test shows that the server blocks unauthorized writes or external sends? How did you rule out duplicate effects on retry?
- Which shared tokens and UI primitives did you use?
- Which stable keys determine ordering and layout? Check that both stay the same in English and Chinese.
- If you replaced an entry or block, which one did you remove?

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
- [ ] Tests cover the change in the right lane, and CI passes.
- [ ] User docs are updated in English and Chinese, including both quickstarts if first use changed.
- [ ] `research_multiplier/agent_guide.md` is updated if commands, decisions, model or network use changed.
- [ ] `changes/<issue>.md` describes the change (optional front matter `bump: minor|major`; do not edit `pyproject.toml` version, `PACKAGE_VERSION`, or `CHANGELOG.md` directly).
- [ ] No secrets, connection strings or research content in logs, URLs or fixtures.
- [ ] Nothing from my machine in files, screenshots, this description or commits: no local paths, personal email or private project details (`python scripts/check_privacy.py --tracked`; sign off with the GitHub noreply address).
- [ ] Every commit is signed off (`git commit -s`).
