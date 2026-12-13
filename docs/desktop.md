# Trellin for macOS

Trellin opens the Research Multiplier workbench in a native macOS window. This local build targets macOS 15 or later on Apple Silicon. The app contains its own Python and workbench. Prepare the local PostgreSQL, pgvector and Lean installation once using the [workspace setup guide](research-foundation.md#set-up-the-workspace). Keep each workspace outside the software checkout.

## Use Trellin

1. Put `Trellin.app` in Applications or in your home folder’s Applications directory. Open Trellin from Launchpad. With no previously opened project, Trellin creates and opens a project named **My research** in its library under `~/Library/Application Support/Trellin/Library`.
2. Use **File → New Project…** to create an independent project in the library. Use **File → Open Project…** to select a registered project. Each project has its own workspace ID, files and PostgreSQL binding. Choose **Existing Folder** to reopen a workspace or select files for a local draft. **PDF Paper** previews only the paper you pick. Review the exact text and PDF pages before drafting, then edit the title, research question and items and select the suggested relations to keep. **Confirm and Create** registers the reviewed project. You can also open a folder directly or create a blank project when there is no readable material or eligible local model.
3. Use **File → Open Folder…** or **⌘O** to open a project at a chosen location. For an ordinary research folder, Trellin saves the workspace in its library and links the chosen folder there. Selecting the folder again reopens the same project. You can select an initialized workspace directly or reopen one in an existing `Trellin` subfolder. Original research files stay where you keep them. For a project configured only through environment variables, use the existing setup flow to save its database logins.
4. Select a graph node and quit with **⌘Q**. On the next open, Trellin restores the last successfully opened project and, when it still exists, the selected node. Existing projects reopen at their registered paths. Trellin keeps the library ready itself: if the last project can no longer be reopened, for example because it belongs to another Trellin installation or its folder was removed, Trellin opens your library instead and says so in a short notice with **Open Project…**.
5. If the database service is temporarily unavailable, restart that service and use **Try Again**. The app uses the local PostgreSQL 18 server with pgvector. Defaults are the Unix socket at `/tmp` and port `5432`. For another local setup, set `RM_DESKTOP_PG_SOCKET` and `RM_DESKTOP_PG_PORT`. The [workbench guide](proof-workbench.md) covers database upgrades.

Open a project linked to a standalone Git checkout, then choose **File → Git Worktrees…**. Give the worktree a name if you want, and click **Create Worktree**. Each checkout starts at the linked folder's current committed version and lives in Trellin's app data. Git shares repository metadata with the linked checkout. Working files, untracked notes and local caches in the linked folder stay where they are. Use **Show in Finder** to open the checkout and use it with your local tools.

**Remove if Clean** keeps worktrees that contain edits, untracked or ignored files, new commits or a Git lock. Use a repository with an existing commit and without local filter drivers, submodules or tracked symbolic links. The checkout is limited to 10,000 files and 256 MiB. This panel manages local checkouts. Normal Git review and integration apply to changes made there.

The left rail has five spaces: **Home**, **Work**, **Chats**, **Team** and **Automation**. **Home** opens the **Project map** directly beside the rail, with connection status next to the zoom controls in the map footer. **Work** opens on the claims board. Its panel starts with **Needs you**: results to approve, questions to answer, failed checks and Agent deliveries, newest first, each in one row whose **Handle** and **Open page** actions appear when you point at it. **Needs you** is the one count of what waits: the rail badge counts the same items, and chips under its heading narrow it to one kind, such as results to approve or starting scopes to confirm. **Views** count all claims, running work, blocked claims and claims **Ready to advance**: open claims whose prerequisites are all proved; **Pinned** holds the claims you pin; **Records** opens **Decision records**, **Agent tasks** and **Library**. Each panel section folds from its heading, and a record page's own groups, such as Library's kinds and sources, hang under its entry and fold with it.

**Handle** or **Go through** in **Needs you** opens a floating window over the board. The board marks the related claim and keeps its position. You can scroll the board by hand to reveal a covered card. Drag the window’s left edge or focus it and use the arrow keys to adjust its width from 420 to 900 pixels. Double-click the edge to restore the default. Trellin remembers your setting. Record a decision to advance to the next item, use **J** and **K** to step through items, or press **Esc** to close the window.

A starting scope to confirm opens with its statement and each outstanding item: confirm or omit each one, add a Lean proposition where it has none, and give one reason. On the **Decision records** page, **Handle** opens the item in the page rather than beside it. A kind of review item that Trellin cannot record yet says so rather than pointing to the command line.

A card shows how a claim was established with a **Lean-checked**, **Certificate-checked** or **Audited proof** badge. A check mark means the evidence was approved in review. **Numeric support** means a numerical check supports an open claim that still needs a proof. The card lists its dependencies and shows how many claims use it. Point at the card to highlight both groups. In the reading area, choose a claim under **Relies on** or **Used by** to open it.

Switch or create projects from the project tile at the top of the rail. Point at a project and choose **⋯** to rename it or remove it from the list. Removing never deletes the project: its folder and database stay on this Mac, and **Open Folder…** adds it back. The project you have open and **My research** cannot be removed. Once you have a project of your own, an empty **My research** leaves the list; Trellin still opens it if nothing else can open. Opening a project folder and changing the library location are in **Settings → Advanced**. **Automation** starts from **New automation** and two templates, and nothing runs until you approve the exact rule. [Automation](research-progress.md)

Press **⌘K** (**Ctrl+K** on other platforms) or use the search button in the left rail to open the **Command palette** anywhere in the workbench. Search the current project for a claim or proof node by title, a complete reference such as `FLOW-09`, a Library entry, a conversation or an Agent. Proof nodes in the open claim appear first, followed by matches from the 40 most recent claims on the Global map. A complete saved reference can open an older node directly. The palette can also open **New theorem…**, **Paper, notes or code…**, **Research references**, the selected claim’s **Proof task**, or a new chat draft. Review and confirm work in the panel that opens.

The project map, Claims board and inspector show recorded proof obligation counts. When none are recorded, the progress label explains what will appear there. In Claims or the claim inspector, open **Results to review** to inspect the recorded results for that claim.

The **+** button in the project map header (**Add to project**) brings material in: **Paper, notes or code…** opens the import, and **New theorem…** enters one theorem. Drop a text, Markdown, TeX or Lean file anywhere on the map to import it; a project without claims shows a drop area in the middle of the map. The map's tools are icons that show their names on hover and focus. Work on one claim, such as **Local lemmas**, **Premises** and **Research references**, is in the claim's context menu.

Use **Find claim** on the project map to search and select a card. In **Agent chat**, search for a recipient or conversation from its chooser. In these search controls and the command palette, use arrow keys to move through options, Enter to select, and Escape to return focus.

In the command palette, start with `#` to search claims, proof nodes and saved references, or `@` to search Agents. The footer lists these prefixes and navigation keys. Press the displayed shortcut, for example **⌥P** on Mac or **Alt+P** elsewhere, while the menu or palette is open.

Open **Help** at the bottom of the rail for short guides to the project map, Agent tasks and proof review. Each guide links to the relevant workbench page. Press **?** or open **Keyboard shortcuts** from Help to see the shortcuts for your platform. The **Details** and **Global map** icons show when their panels are open. With focus on the project map or its toolbar, press **I** for Details or **M** for Global map. Point at or keyboard-focus an icon to see its shortcut.

The proof header shows the path from the project map to the claim and selected node. Choose the claim name to select its goal, or the map control to return to the canvas. In Agent tasks, a handoff task links to its source delivery in the task path.

The open claim and node are part of the address, as `#workbench/claim/<claim-id>/node/<node-id>`. Use the browser's Back and Forward to move between the map, the claim and the claim you opened before, or copy the address to come back to the same proof. Choosing another node in the same proof updates the address without adding a Back step. If the claim or node no longer exists, the map or the claim's goal opens with a notice.

Arrow keys pan when the canvas has focus. To move a focused card, open its context menu with **⇧F10** (**Shift+F10** on other platforms) and choose **Move card**. Use the arrow keys to preview the new position. Hold **Shift** for larger steps. Press **Enter** to save the position or **Escape** to cancel.

Open a proof to start at a readable zoom on the main canvas. **Fit to window** shows the whole graph. Select a node to read its full formula and Lean statement in the inspector. Hover over an activity count or check the inspector to see the recorded Agent and model. The footer shows labelled proof counts. In a narrow window, **Status** opens the full list when the labels run out of space. **Edge styles** opens the legend for the current view. Switch to **References** to see recorded uses, allowed premises and planned steps distinguished by line style.

Changing the interface language keeps proof nodes in the same order and preserves their references and saved card sizes.

In **If withdrawn**, the graph legend and inspector show the same total of affected records, including other claims, and identify the premise being previewed. Open other proof actions from **Proof**.

In a narrow inspector, each affected record has a full-width title with its status on the next line. The impact summary sits below the list heading.

Selected map cards, proof nodes and review rows have a Navy edge and a light tint. Hover adds a neutral highlight, and keyboard focus adds an offset outline. A spinner and count inside a proof node show its running jobs.

Drag from a card’s bottom handle to connect two claims. The preview shows the saved route and both attachment points over an eligible card. Select a link to see the two claim names, remove it or undo a removal.

Click a project map card to inspect the claim. Double-click the card or press **Enter** on it to open its proof. Use **Project map** or **Escape** to return. In a narrow window, **Escape** first closes the details drawer and leaves the selected node active. The zoom buttons sit below the canvas. Right-click a card or proof node for its actions, or press **Shift+F10** with the item focused. **Write proof note** opens the note editor for that node. **Show in Library** lists recorded sources used by the claim.

Open **Agent chat** to start typing, or press **@** at the start of a draft to choose a recipient. A new conversation starts with the Agent you talked to most recently, or the first saved Agent when there is no conversation yet, and displays its name. Choose another recipient from the chooser and the draft remembers it. Use **Add an Agent** if the project has none. The suggested prompts fill the draft. **Request details** opens the local conversation and shows the outgoing message for review. Send with **Enter** or **Send**. Use **Ask an Agent** on a claim or proof node when you want to attach that context. **Open full conversation** moves the current conversation and its draft to Chats, where the dock remains collapsed.

Agent chat opens at the lower right, clear of the inspector and canvas controls. Drag the top or left edge, or the top-left corner, to resize. Focus an edge and use the arrow keys to resize with the keyboard. Use **Maximize Agent chat** to fill the available area and **Restore chat size** to return to your saved size. Collapsing the panel, switching pages or reopening Trellin keeps your size. Suggestions follow the selected claim or proof node. An existing conversation has a **Send without earlier messages** checkbox that keeps previous turns out of each request while it is checked.

Use **Agent activity** in the bottom bar to see recorded proof and model jobs, Agent tasks, conversations and results waiting for you. Filter by state and open an item to go to its job, proof, conversation or review. The Team badge counts running activity across the project. Claims and Chats show the count for the claim or proof node they display. Choose **Open full activity** in the drawer for the same list in a full page. **Team → Jobs** stays separate: it is a table of each proof and model job with its model, provider and run time. The **Work** rail icon shows how many items are waiting for you. A chat without messages opens at the height of its composer and suggestions.

**Work → Decision records** lists the decisions you and others recorded, newest first: results approved or returned, starting scopes confirmed, and claims frozen, withdrawn or restored, each with who decided, the reason and when. Filter it to results, claims or starting scopes, and open a decision's claim from its row. What still waits for you is in **Needs you**; the Work badge counts the same items.

When a result is waiting, open it from **Needs you**, or choose **Review** from its inspector or the queue above it. Write the reason, or pick a suggested one, and choose **Approve and next** (**⌘↵**, or **Ctrl+Enter** on other platforms) or **Return**. The next waiting item opens in its place. Trellin records approval as acceptance of the evidence and records the reviewer’s attribution.

When the inspector is narrow, open **More inspector actions** to reach actions that do not fit beside the primary action.

In Library, hover over a row or focus it with the keyboard to reveal its **Edit statement** icon. From a focused row, press **Tab** and then **Enter** to open the revision form. You can also open it from the entry inspector.

The project map, claim inspector and Claims page show the claim’s recorded review, decision and verification state. Select a claim to load its current proof task. The count covers obligations recorded in reduction routes for the current Lean statement. An obligation counts as verified while its checked proof remains current. If two routes record the same proposition, each occurrence counts in its route.

In **Work → Claims**, **Display** chooses the layout: **By domain** puts claims in one row per domain and one column per status, **Status board** groups them by status only, **List** puts each claim on its own line and **Table** aligns their fields. Claims starts by domain. Columns share the window up to a comfortable card width, and statuses with no claims other than In progress and Proved take no room, so the board scrolls sideways only in a narrow window; the domain names stay at the left while it does. Fold a domain row to one line of counts. Each card shows its code, title and one segment per proof obligation: verified, running, open or failed. **Display** also sets the density, whether proved claims show as cards or one line, and how many cards a cell shows before **Show N more**. **Filter** narrows the board by domain and status, and each active condition appears as a chip under the header; remove it with ×. **Search** matches a code, title or domain, and **New claim** opens **New theorem**.

Open a card in the default **By domain** layout, or choose a claim under **Pinned**, to read it alongside a list grouped by domain. Press **J** for the next claim or **K** for the previous one. Press **Esc** or choose **Board** to return to the same filters and scroll position. **Status board**, **List** and **Table** keep their inline previews.

- **Read the claim.** Check the statement and expand the Lean code if needed. **Now** shows the next action for this claim, such as **Review result**, **View run**, **View blocker** or **Start proof task**.
- **Follow the proof.** Select a row under **Proof obligations** to open that step on the proof canvas. Check the evidence, related claims and **Recent activity** alongside the statement. The header offers **Ask an Agent**, **New proof task** and **Proof canvas**.
- **Adjust the list.** Drag its right edge or focus the divider and use the arrow keys to set the width from 240 to 440 pixels. Double-click to reset it to 300 pixels. Trellin remembers the width on this device. In a narrow window the columns stack.

In **Work → Agent tasks**, choose **Display → Board**, **List** or **Table**. The default is **List**. Open task details in any layout. Claims and Agent tasks remember their layouts separately on this device.

In **Work → Research issues**, cards follow the recorded Squad state. Filter by view, claim, or named Agent. Open a card for its scope, properties and the current run activity. Returning to the board restores the active filters and the card position. **Agent tasks** still opens earlier, project-level work.

In List or Table, use the checkboxes to select items. Shift-click a checkbox to include the rows between it and the last selection. With the list or table focused, press **⌘A** (**Ctrl+A** on Windows) to select every visible item or **Esc** to clear. **Copy record IDs** puts the selected claim or Agent task IDs on the clipboard in display order.

**Team** opens on **Agents**. Assign a task or edit a saved profile here. Expand **Run history by provider and model** to search project activity. Add model connections in [Team → Models](project-intake.md#connect-a-model). To check your setup, open **Team → This computer**, expand **System details and environment check**, and choose **Run check**. For a managed installation with tools outside the standard locations, the Trellin launch environment can supply colon-separated absolute directories through `RM_DESKTOP_TOOL_PATH`.

Open a bound project and choose **File → Back Up and Upgrade Project…**. Confirm the project path in the Mac dialog. **Proof activity** can also offer **Back up and upgrade** when it needs a newer database. Trellin verifies a local archive containing the project files and PostgreSQL snapshot before it upgrades the selected database, then reopens the project. Keep the archive for recovery. The dialog requires this project’s saved database owner login. The backup uses PostgreSQL client tools at least as new as the server, found on `PATH` or in the usual install locations such as Homebrew's `postgresql@N`. If none is installed, the message names the version to install.

### Approved Squad runs

Database revision 0086 adds the private Workbench Squad interface. Scope an approved run to a saved Work offer and named executor and reviewer. The Workbench resolves their recorded roles, sources, connections and execution limits before each call. Input pins supply identifiers and hashes. An external connection requires confirmation of the disclosed Work and previously recorded deliveries that it can receive.

The local authenticated endpoint `/api/squad-runs/preview` shows the scope for a proposed run. Approve it through `/api/squad-runs/approve`. Read the stage, responsible Agent, exact receipts and final report through `/api/squad-runs?run=…`. Work can resume when the project reopens. A call whose submission outcome is unknown stays blocked. Inspect the provider record and record the resolution for that exact call via `/api/squad-runs/reconcile` before a separate authorization. This first preset uses capped structured model calls and has one rework round.

A Workbench integration can request a dependency proposal in ordinary written Squad Work bound to the dependent claim’s goal. The calling integration supplies the prerequisite’s exact claim UUID and frozen contract digest within the authorized Work context. The acceptance criteria can request this versioned JSON object as the full draft body. The example shows the Agent contract for this private read. A researcher-facing prerequisite picker is not yet available.

```json
{"type":"trellin.claim-dependency","version":1,"prerequisite":{"claim_id":"11111111-2222-4333-8444-555555555555","contract_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},"reason":"The estimate uses this claim's upper bound."}
```

After an independent accepting review, the local authenticated `GET /api/work-results/delivery-placement-preview?run=UUID` can return `relation_preview` with status `proposed`, kind `depends_on`, both frozen endpoints, and the delivery, review and input references. This read requires database revision 0089 or later. A stale input or endpoint, an ambiguous draft, or an already recorded dependency suppresses the proposal. The separate attachment decision signs only the delivery’s placement. The proposal carries no proof, adoption or graph write.

When both roles use a verified on-device Ollama connection, a run with pinned linked files also approves their exact UTF-8 text, up to 16 selected files and 18,000 bytes in total. The existing authenticated `POST /api/model-connections/add` endpoint accepts `{"provider":"ollama-native","model":"<installed model>"}` without a key. The connection resolves the explicit `:local` selector at the fixed loopback service and checks that it provides local completion before work is sent. Squad clients can list these connections with `GET /api/model-connections?scope=squad`.

The preview binds the selected versions and snapshot digest to the approval. Trellin checks the live versions before the first dispatch. An already delivered result is reviewed against that same snapshot, including after the original file changes and the project is reopened. Current Work still reflects the live input change. The authorized researcher can reopen the archived input at `/api/squad-runs/source-snapshot?run=…`. Older runs and runs with external connections retain the existing digest-only input format.

#### Automatic assignment for one Research Issue

An authorized local Workbench integration can let Trellin choose an executor from a small set of approved Squads. Each option has a named executor, a separate reviewer and an on-device model connection for both roles. Trellin checks the current candidates against the issue's capabilities, inputs and project budget before assigning work. The existing Squad runner handles review, rework and recovery. The card and run continue to use the original Research Issue and its receipts.

Open a saved issue in **Work → Research issues**, then choose **Set up automatic dispatch**. Select the Squads you want Trellin to consider, review the named executor and reviewer for each eligible option, then authorize once. The board shows a waiting issue, the assigned Agents, the current stage, and any recorded blocker. A waiting authorization can be withdrawn in the issue.

This private integration requires schema 0092. Send `POST /api/squad-runs/auto-claim/preview` with `run_id`, `offer_id`, up to 12 `squad_ids`, and optional `required_tools`. Show the eligible options, exclusions and disclosed scopes to the researcher. Send the same request to `POST /api/squad-runs/auto-claim/authorize` with the returned token and `confirm_external: false` after they approve. An authorization allows one run with up to four model calls and one rework round, under the existing project budget.

Read the assignment via `GET /api/squad-runs/auto-claim?offer=UUID` and follow the assigned run through the existing Squad endpoint. When all current options fail validation, the authorization stays pending. Use `POST /api/squad-runs/auto-claim/revoke` with `run_id` to withdraw pending permission. A separate approval is required to change the candidate set or restart the work in a restored copy.

## Manage storage

The default location needs no action. Moving the library is an advanced tool, for example to keep it on another disk. Open **Trellin → Settings… → Storage** or press **⌘,** to see the active library location and open it in Finder. **Move Data…** lets you select the parent for a new **Trellin Library** folder. Review the exact old and new paths and confirm the move. Trellin copies the managed library, verifies its files, workspace IDs and existing database bindings, then switches the registered location. The original is retained as a recovery copy. An interrupted or failed check leaves the original library active. Open a managed project's new location from **Open Project…**.

The move applies to the library, its settings and the managed project files under it. External projects and explicitly exported files stay at their chosen locations. PostgreSQL keeps its existing storage and database bindings. Trellin's application support directory retains the small location record and application settings. The library itself remembers the last opened project and selected node by project ID, so moving the library keeps that state with it; any earlier macOS preference (`lastWorkspaceV1`) is migrated once and then ignored. If the library's registry or lock file is missing, Trellin rebuilds it automatically from the managed workspaces' `.trellin-managed.json` markers before opening, including after Move Data. Database logins remain in their protected configuration.

Use the existing [project backup workflow](research-foundation.md#recover-and-monitor) to preserve a project's files and PostgreSQL snapshot together. Keep app preferences and the registered library location separately when backing up Trellin's settings. A project archive can be restored as an independent project.

The restored project has a new workspace and database identity. Its Work list includes the local researcher's archived assignments, deliveries and reviews. Archived tasks carry their original workspace ID in `archived_workspace_id`. Receipt verification uses the original attempt and exact artifact bytes. Queued and interrupted assignments remain historical across subsequent restores. Configure a local Agent and approve a new assignment to resume work. Linked-file offers retain their archived pins. For new work, explicitly attach the chosen source to the registered restored project and verify selected inputs against their expected digests. Create a new Work offer with the recovered project's reference IDs, then separately approve its run. Keep the original archive to recover history from restorations made before Trellin recorded archive ancestry. If an import into an empty target database is rejected, the restored project stays unpublished. Use a new empty target database for a retry.

Open **Settings** with the gear at the bottom of the rail. Settings changes things in place: language, layout, keyboard shortcuts, updates and, in the Mac app, **Advanced**. Settings has no links to other pages. Manage connections in **Team → Models**, check your setup in **Team → This computer**, and manage rules in **Automation**. Search Settings for a control, for example **keyboard shortcuts**. Language and layout preferences are saved on this Mac in the app, or in the browser in a browser session. To find anything else, use the command palette (**⌘K**).

Under **Settings → Appearance**, choose **System**, **Light** or **Dark**. **System** follows changes to your device’s color theme. Turn on **Reduce motion** to limit animation even when your device allows it. Trellin always respects the system’s reduced motion setting. **Reset appearance** returns both choices to the system defaults and leaves your layout alone.

You can also search Settings for **dark** or **reduce motion** and change these options directly in the results. The Mac app keeps the choices until you close this window. In a browser they stay on this device for the same site and update across its open tabs. If the browser blocks storage, a message tells you the changes will last only until you reload.

**Settings → Updates** shows the installed version and a manual check for new stable releases. Automatic checks are off by default. If enabled, Trellin checks at most once every 24 hours while the workbench is open. The check requests public release metadata from GitHub without sending project data or credentials. You can open the release notes in your browser and choose when to install the update.

## Build for local review

Use an Apple Silicon Mac with the Xcode Command Line Tools, Git and HTTPS access to the runtime and package archives. Build from a Git checkout with the compiled workbench committed. The build checks the runtime archive and wheel hashes. The output folder must already exist outside the checkout.

```sh
desktop/macos/build.sh /absolute/path/to/local-review
```

The result is an ad hoc signed `Trellin.app` for local review. By default, `build.sh` gives development builds a separate bundle identifier (`org.researchmultiplier.trellin.dev`; pass `--trial` for `org.researchmultiplier.trellin.trial`) so local and trial builds never share preferences with an installed app. Pass `--release` to build with the installed bundle identifier (`org.researchmultiplier.trellin`). To run the automated desktop checks and existing offline tests from the checkout:

```sh
python -m pytest -m offline
desktop/macos/tests/run-swift-tests.sh
```

The screens shown before the workbench opens (opening, choosing a folder, and problems such as an unavailable database) share one native component that uses the workbench's colours, type and button styles. Each problem offers one primary action that leads to a fix. Problems with a project lead back to **Open Library**, and only the folder flow offers **Open Folder…**. Each screen keeps the path and error code behind **Show Details**. To review every screen in light and dark, render them into an existing folder outside the checkout:

```sh
desktop/macos/tests/render-status-screens.sh /absolute/path/to/renders en
desktop/macos/tests/render-status-screens.sh /absolute/path/to/renders zh-Hans
```

Reference renders are in [images/desktop-status](images/desktop-status/).

## Preview selected sources before creating a project

The native launcher has private one-shot commands for the future project intake screen. Where specified, a command accepts one UTF-8 JSON object on standard input. The limit is 64 KiB, or 256 KiB for confirmation. Replies on standard output use version 1. Only the native caller receives the local path, directory identity and source provenance.

| Launcher flag | JSON input | Ready reply |
| --- | --- | --- |
| `--intake-inspect` | `{"root":"<absolute directory from the native picker>"}` | `selection` contains the canonical `root`, its local `identity`, and `workspace` |
| `--intake-preview` | The returned `root` and `identity`, plus `references` (an ordered list of objects with `path` and optional expected `sha256`) | `files` contains one result per requested relative path |
| `--intake-models` | None | `models` lists eligible on-device Ollama model names |
| `--intake-draft` | The inspected `root` and `identity`, the explicitly chosen `model`, and `references` with each selected `path` and its previously previewed `sha256` | `draft` contains an editable proposal with source evidence |
| `--intake-confirm` | `operation_id` (canonical UUID), `mode` (`folder` or `paper`), the inspected `root` and `identity`, and the edited `draft` | `project` identifies the registered managed project |
| `--intake-read PROJECT_ID` | None | `draft` is the saved proposal for that project |

A non-null `workspace` names an existing workspace candidate at the selected folder or its legacy `Trellin` child. Use the normal reopen flow to validate the workspace. A null value allows text preview. Preview checks the selected directory identity and workspace markers again before returning. A root failure or malformed request returns a fixed error code and no files.

Choose up to 16 distinct relative paths. TXT, Markdown (`.md`, `.markdown`), TeX and Lean files must be ordinary UTF-8 text files. An `available` text result includes the relative path, the exact text (including its original line endings) and the SHA-256 of the original bytes. A file that cannot fit the remaining text budget is skipped in full. Bytes read for a text file still count when decoding or digest checks fail.

The macOS application previews a text-bearing PDF with the bundled PDFKit helper. A successful PDF result returns `path`, `sha256` of the original PDF bytes, `page_count`, `pages_included_through`, and `pages`. Each entry in `pages` contains the original 1-based physical `page` and its extracted `text`. Pages with no extractable text do not appear in the array. When `pages_included_through` is less than `page_count`, the preview covers only that prefix of the document. A page is included in full or omitted.

Each request caps PDF reads at 16 MiB in total and the PDF extraction deadline at ten seconds. PDF documents above 128 pages are reported separately. Extracted PDF text and selected text files share the 18,000-byte text budget. A PDF error is a `path` and a fixed `status`, such as `pdf_no_text` for a scanned PDF, `pdf_locked`, `pdf_invalid`, `pdf_page_limit`, `pdf_text_limit`, `pdf_timeout`, or `pdf_unavailable` when the helper cannot be used. For unreadable material, paste selected text or continue manually in the existing intake flow.

Filesystem and text failures return the existing `unsupported`, `missing`, `inaccessible`, `too_large`, `invalid_utf8`, `binary`, `empty`, `changed`, or `unstable` status. Source inspection and preview read only explicitly selected material and do not call a model.

### Generate an on-device draft

Use the preview digests for exactly the files the researcher chooses to include. A changed, unstable, unavailable or unreadable selected file stops the draft before completion is requested. The model receives only the selected passage text and opaque identifiers, while paths, raw file digests and physical PDF page numbers are kept in the private launcher. Model discovery and completion reuse the existing on-device Ollama selection.

The transient `draft` returns a suggested `title`, `question`, `sources`, `items` and `links`. Each item keeps its editable `label` separate from the exact `source.quote`, with the source's relative path, raw digest and physical `page` when applicable. Sources retain partial PDF coverage. A `suggested_dependency` link points from an item to its suggested prerequisite. Draft items and links are proposals for review. Generation does not create or update a project, store model transcripts or take a budget reservation from an open project.

Model selection, completion or response validation can return `intake-model-unavailable`, `intake-model-failed` or `intake-model-output`. Review the input or choose another local model. Failure replies omit source passages and provider diagnostics.

### Confirm the draft and reopen the project

Send confirmation only after the researcher reviews and edits the proposal. The draft title must be a valid project name of at most 120 characters. The `paper` mode accepts one selected PDF and leaves its parent free for other paper projects. The `folder` mode associates the selected directory with the project. An association that already belongs to an existing project returns `workspace-occupied`. To reopen that existing project, use the normal folder flow.

On the first confirmation, the launcher rechecks the selected source hashes and each item's exact quote at its recorded location. The accepted proposal is saved as `inputs/project-intake.json` before the project is published in the library. It travels with project backup and restore. The proposal preserves the edited labels and suggested dependencies for review. Only relative source paths appear inside this project input.

Reuse the same operation UUID and request if the reply was interrupted. A completed retry returns the same registered project even after a source is edited or is offline. Reusing the UUID for different content returns `storage-stale`. For an interrupted publication, the launcher can recover from the app-owned reserved slot. An intentionally removed project is restored only through the existing reopen flow. Use the returned ID with the normal registered-project launcher and `--intake-read` to recover the accepted draft.

## Check a linked source through the launcher

The private desktop launcher can inspect, rebind and check a registered linked folder by its project UUID. The reply uses its existing version-1 envelope. A file reference uses that UUID and its path relative to the source root. Absolute source paths stay in local app data and the private storage exchange.

| Launcher arguments | UTF-8 JSON on standard input | Payload inside `source` |
| --- | --- | --- |
| `--storage-source PROJECT_UUID` | None | `source_id`, `root`, `revision`, `status` |
| `--storage-rebind-source PROJECT_UUID` | Object with `expected_root`, `expected_revision` and `root` | `source_id`, `root`, `revision`, `status` |
| `--storage-check-source PROJECT_UUID` | Object with `references`, an array of objects with `path` and optional prior `sha256` | `source_id`, `status`, `files` |

Rebind after the researcher selects the replacement directory. Submit the saved path and revision from the source reply, even if that directory is offline. A stale request returns `storage-stale`. Reload the binding before a retry. A repeat confirmation for the current directory keeps its revision. Replacing the directory at the same path requires a new explicit confirmation.

The checker compares the saved local filesystem identity with the opened directory before reading any referenced file. The source reports `identity_changed` for a mismatch, `unavailable` if the directory cannot be opened, and `needs_confirmation` for a readable legacy binding without an identity. The project can still reopen in these states. The identity is local to this device and filesystem. Remounting or moving to another volume can require explicit confirmation.

Confirming a source updates its managed binding marker. Trellin 1.0.151 cannot open the updated marker. To return to that version, restore the matching pre-upgrade application data and project backup.

Checks read a batch of up to 16 named regular files, at most 4 MiB per file, and return paths, status and available SHA-256 values. A source that is unavailable, unconfirmed, mismatched or unstable has an empty file list. A missing file in a reachable source has its own status. A change observed during a check returns `unstable` for a retry. The check follows no symbolic links and changes no original files. These commands are backend integration points for future desktop controls.

### Attach a verified source to a restored project

Open the restored workspace once to register it and use its saved database login. The private launcher accepts `--storage-attach-source PROJECT_UUID` with a UTF-8 JSON object on standard input. Supply the chosen absolute `root` and a nonempty list of up to 16 `references`, each containing a relative `path` and its expected `sha256`. The reference check finishes before the library publishes the local binding and new locators. The reply returns `source` and `references`. An identical confirmed attachment can be retried with the same reference IDs. Reopen the restored project to start observing the selected locators.

To reconnect after a move or directory replacement, use the same command with the current source `expected_revision`, the chosen new `root` and previously tracked path/digest pairs. Trellin verifies the selected files in the destination before updating the source binding. Existing reference IDs are retained.

This binding belongs to the registered restored project. An original managed project can keep the same source and still open through **Open Folder**. Open the restored project by its own registered ID. New offers use the new reference IDs and current workspace, while historical Work continues to display the archived receipts and pins.

### Retrieve a reviewed patch from a linked project

In the Mac app, open the final delivery or its accepting review in **Agent Work**, then choose **File → Export Reviewed Patch**. The Save panel shows whether the linked source still matches. Choose a destination to save the exact reviewed patch. Earlier proposals remain in Work history.

For a Squad with two local Ollama roles and pinned text files, the private workbench preview and approval accept `"output": "patch"`. Trellin freezes the relative paths, locator versions and source bytes with the approval. Git must be available for the temporary replay of each proposed replacement against the approved bytes. The reviewer gets that exact proposal, and any return uses the same frozen inputs for rework.

After an accepting review, `GET /api/squad-runs/reviewed-patch?run=UUID` returns the patch and its delivery and review receipt digests. The source status is `ready` if a fresh read matches the approved bindings and inputs, `changed` when the checked versions differ, or `unavailable` if they cannot be verified. An authorized archived run returns the historical patch with `archived` status. The status describes the check at retrieval time. The researcher decides whether to incorporate the patch. Portable archives retain the relative paths and locator versions recorded in approved patch snapshots and receipts. The live locator catalog and absolute source binding stay on the Mac.

The patch detail includes `source_conflicts`. A changed binding reports `binding_changed`. A moved or replaced locator reports `locator_changed` and its reference ID. The verifier compares those records before opening the approved files. File-level reasons identify changed, missing, unstable, oversized or unavailable files by their reference IDs.

To save the exact reviewed UTF-8 patch, request `GET /api/squad-runs/reviewed-patch/download?run=UUID` using the same local session header. It returns an attachment named `reviewed-patch-UUID.patch`, including when the current files conflict or the patch is archived. Export reads the frozen delivery and its review. Use the detail endpoint to check the current source before deliberate incorporation.

### Check and repair tracked file references

Tracking records one local locator with its stable `id`, `revision`, relative `path` and recorded `sha256`. A workspace keeps up to 128 locators in one app-owned metadata file. They move with the application library. They are local navigation state and do not enter portable research archives.

| Launcher arguments | UTF-8 JSON on standard input | Payload inside `source` |
| --- | --- | --- |
| `--storage-list-source-references PROJECT_UUID` | None | `source_id`, `revision`, `references` |
| `--storage-track-source-reference PROJECT_UUID` | Object with `path` and `expected_revision` | `source_id`, `revision`, `reference` |
| `--storage-check-source-references PROJECT_UUID` | Object with up to 16 distinct UUIDs in `reference_ids` | `source_id`, `revision`, `status`, `files` |
| `--storage-repair-source-reference PROJECT_UUID` | Object with `reference_id`, `expected_revision`, `expected_reference_revision` and the selected `path` | `source_id`, `revision`, `reference` |

The top-level `revision` identifies the source binding. The locator's `revision` identifies the saved path. Tracking an already recorded path keeps its original hash. Each successful check reports the current observation alongside `reference_id` and `recorded_sha256`. It leaves the recorded hash untouched. A check runs when requested and reports an unavailable, unconfirmed or mismatched source without opening its files.

The checker revalidates the observed paths at the end of the batch without hashing them again. Edits made after that observation appear in the next check.

To repair a missing path, the researcher chooses an untracked candidate in the same linked root. The checker verifies its digest against the recorded version and verifies the original path is still missing. A successful repair keeps the reference ID and hash. It updates only the locator path and revision. A stale request should reload the source and locator before retrying.

### Background source observations

The native workbench observes only its current linked project's registered locators. It samples up to 16 paths per pass, about once per second while the project is open. The first pass through the locators compares their current hashes with the recorded versions. Later passes hash files whose metadata changed and retry unstable observations. Reopening catches changes still present from when the app was closed. The observer closes with the native session.

The authenticated local workbench can read the current snapshot at `GET /api/source-observations`. An inactive or rechecking source has no file observations. Each complete observation lists the source binding revision and registered reference IDs with their recorded and observed digests where available. Its generation changes when the session's published snapshot changes. The reply contains no file paths or contents. The observer leaves the research directory and accepted hashes intact.

## Validate the signed build

Use a fresh virtual environment outside the checkout and the app for the [installed-wheel compatibility suite](../tests/compat_validation/README.md). Install the wheel with the exact version declared in `tests/compat_validation/PACKAGE_VERSION` and keep test projects, databases and logs in disposable locations. The runner rejects a Python interpreter or package installed inside a macOS app before it starts the tests.

Use the signed app from Launchpad with an isolated application profile, a disposable data home, and [local Lean and PostgreSQL](research-foundation.md). Verify that a clean first launch creates and opens the default library, and that restarting restores the same workspace. Use a public managed case and a separate public external case to verify both database bindings and saved proof histories. In Storage settings, preview and confirm the move to an unused location. Reopen both projects and compare their IDs, evidence, and files with the original records. Verify that a rejected destination leaves the active library usable.

After quitting the app, verify the same bundle’s signature.

```sh
codesign --verify --deep --strict /absolute/path/to/local-review/Trellin.app
```
