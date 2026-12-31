import AppKit
import SwiftUI
import UniformTypeIdentifiers
import WebKit

func localized(_ key: String) -> String {
    Bundle.main.localizedString(forKey: key, value: nil, table: nil)
}

/// The project Trellin creates keeps an English name on disk and is shown in the app's language (#302).
func displayProjectName(_ name: String) -> String {
    name == "My research" ? localized("project.default") : name
}

@main
final class Trellin: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate,
                     WKScriptMessageHandler, WKScriptMessageHandlerWithReply, NSWindowDelegate, NSMenuItemValidation {
    private static let windowSurface = WorkbenchTokens.rail
    private let defaults = UserDefaults.standard
    private let bridge = "trellinPosition"
    private let upgradeBridge = "trellinUpgradeProject"
    private let projectsBridge = "trellinProjects"
    private let chatSizeBridge = "trellinAgentChatSize"
    private let chatSizeKey = "agentChatSizeV1"
    private let atlasBoxBridge = "trellinAtlasBox"
    private let atlasBoxKey = "atlasBoxV1"
    private let workPinsBridge = "trellinWorkPins"
    private let workPinsKey = "workPinsV1"
    private let tabsBridge = "trellinTabs"
    private let tabsKey = "workbenchTabsV1"
    private let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1260, height: 820),
                                  styleMask: [.titled, .closable, .miniaturizable, .resizable],
                                  backing: .buffered, defer: false)
    private var last: LastWorkspace?
    private var requested: URL?
    private var requestedLaunch: WorkbenchLaunch = .reopen
    private var proofSwitchRecovery: ProjectSwitchRecovery?
    private var child: WorkbenchProcess?
    private var webView: WKWebView?
    private var noticeView: NSView?
    private var serverURL: URL?
    private var starting = false
    private var movingStorage = false
    private var upgradingProject = false
    private var resolvingProject = false
    private var reviewedPatchRequest: UUID?
    private var intake: ProjectIntakePanel?
    private var worktreeSession: ProjectWorktreesSession?
    private var confirmingIntake: Bool { intake?.session.frozen != nil && intake?.session.busy == true }

    private var storageBusy: Bool { movingStorage || upgradingProject }
    private lazy var storageSettings = StorageSettings(window: window) { [weak self] plan in
        self?.moveStorage(plan)
    }

    private var canPresent: Bool {
        !starting && !resolvingProject && !storageBusy && !storageSettings.busy && intake == nil &&
            window.attachedSheet == nil && (proofSwitchRecovery == nil || webView == nil)
    }

    private var workspaceForUpgrade: URL? {
        canPresent && serverURL != nil ? requested : nil
    }

    private var runtime: URL? {
        guard let runtime = Bundle.main.resourceURL?.appendingPathComponent("python/bin/python3"),
              FileManager.default.isExecutableFile(atPath: runtime.path) else { return nil }
        return runtime
    }

    static func main() {
        let app = NSApplication.shared
        let delegate = Trellin()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setUpMenu()
        window.title = "Trellin"
        // Keep AppKit's window controls while matching the rail's gray surface.
        window.titlebarAppearsTransparent = true
        window.backgroundColor = Self.windowSurface
        window.minSize = NSSize(width: 640, height: 460)
        window.tabbingMode = .disallowed
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("TrellinWorkbench")
        // Restore from the library's own settings; migrate legacy macOS preferences once (#285).
        open(LegacyPreferencesMigration.initialLaunch(from: defaults))
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        storageBusy || confirmingIntake || worktreeSession?.busy == true ? .terminateCancel : .terminateNow
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        !storageBusy && !confirmingIntake && worktreeSession?.busy != true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) { intake?.session.cancel(); stop() }

    private func setUpMenu() {
        let menu = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        let settings = appMenu.addItem(withTitle: localized("settings"), action: #selector(showStorage), keyEquivalent: ",")
        settings.target = self
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: localized("quit"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        menu.addItem(appItem)

        let fileItem = NSMenuItem()
        let fileMenu = NSMenu(title: localized("file"))
        let create = fileMenu.addItem(withTitle: localized("projects.new"), action: #selector(newProject), keyEquivalent: "n")
        create.target = self
        let project = fileMenu.addItem(withTitle: localized("projects.open"), action: #selector(chooseProject), keyEquivalent: "")
        project.target = self
        let choose = fileMenu.addItem(withTitle: localized("choose"), action: #selector(chooseWorkspace), keyEquivalent: "o")
        choose.target = self
        let worktrees = fileMenu.addItem(withTitle: localized("worktrees.menu"), action: #selector(showWorktrees),
                                         keyEquivalent: "")
        worktrees.target = self
        fileMenu.addItem(.separator())
        let upgrade = fileMenu.addItem(withTitle: localized("upgrade.menu"), action: #selector(confirmProjectUpgrade),
                                       keyEquivalent: "")
        upgrade.target = self
        fileMenu.addItem(.separator())
        let export = fileMenu.addItem(withTitle: localized("patch.export.menu"), action: #selector(exportReviewedPatch),
                                      keyEquivalent: "")
        export.target = self
        fileMenu.addItem(.separator())
        let newTab = fileMenu.addItem(withTitle: localized("tabs.new"), action: #selector(newWorkbenchTab), keyEquivalent: "t")
        newTab.target = self
        let closeTab = fileMenu.addItem(withTitle: localized("tabs.close"), action: #selector(closeWorkbenchTabOrWindow), keyEquivalent: "w")
        closeTab.target = self
        fileItem.submenu = fileMenu
        menu.addItem(fileItem)

        let navItem = NSMenuItem()
        let navMenu = NSMenu(title: localized("tabs.menu"))
        let back = navMenu.addItem(withTitle: localized("tabs.back"), action: #selector(workbenchTabBack), keyEquivalent: "[")
        back.target = self
        let forward = navMenu.addItem(withTitle: localized("tabs.forward"), action: #selector(workbenchTabForward), keyEquivalent: "]")
        forward.target = self
        navMenu.addItem(.separator())
        for index in 1...9 {
            let item = navMenu.addItem(
                withTitle: index == 9 ? localized("tabs.selectLast") : "\(localized("tabs.select")) \(index)",
                action: #selector(selectWorkbenchTab(_:)),
                keyEquivalent: "\(index)"
            )
            item.tag = index
            item.target = self
        }
        navItem.submenu = navMenu
        menu.addItem(navItem)
        NSApp.mainMenu = menu
    }

    @objc private func newWorkbenchTab() {
        guard let script = WorkbenchTabBridge.commandScript("new-tab") else { return }
        webView?.evaluateJavaScript(script, completionHandler: nil)
    }

    @objc private func closeWorkbenchTabOrWindow() {
        guard let web = webView, let script = WorkbenchTabBridge.commandScript("close-tab") else {
            window.performClose(nil)
            return
        }
        web.evaluateJavaScript(script) { [weak self] result, _ in
            if (result as? Bool) != true {
                self?.window.performClose(nil)
            }
        }
    }

    @objc private func workbenchTabBack() {
        guard let script = WorkbenchTabBridge.commandScript("back") else { return }
        webView?.evaluateJavaScript(script, completionHandler: nil)
    }

    @objc private func workbenchTabForward() {
        guard let script = WorkbenchTabBridge.commandScript("forward") else { return }
        webView?.evaluateJavaScript(script, completionHandler: nil)
    }

    @objc private func selectWorkbenchTab(_ sender: NSMenuItem) {
        guard let script = WorkbenchTabBridge.commandScript("select-index", index: sender.tag) else { return }
        webView?.evaluateJavaScript(script, completionHandler: nil)
    }

    @objc private func showWorktrees() {
        guard canPresent, serverURL != nil, let runtime, let project = last?.projectId else { return }
        let panel = NSPanel(contentRect: .zero, styleMask: [.titled], backing: .buffered, defer: false)
        panel.isReleasedWhenClosed = false
        let session = ProjectWorktreesSession(project: project, run: { command, completion in
            StorageProcess.run(command, runtime: runtime, completion: completion)
        }, reveal: { NSWorkspace.shared.activateFileViewerSelecting([$0]) })
        worktreeSession = session
        panel.contentViewController = NSHostingController(rootView: ProjectWorktreesView(session: session) {
            [weak self, weak panel] in
            guard let self, let panel, !session.busy else { return }
            self.window.endSheet(panel)
            self.worktreeSession = nil
        })
        window.beginSheet(panel)
    }

    @objc private func showStorage() {
        guard canPresent, let runtime else { return }
        storageSettings.show(runtime: runtime)
    }

    @objc private func newProject() {
        guard canPresent, let runtime else { return }
        let session = ProjectIntakeSession(run: IntakeCommand.runner(runtime: runtime)) { [weak self] destination in
            guard let self, let current = self.intake else { return }
            self.window.endSheet(current.panel)
            self.intake = nil
            if let destination { self.switchProject(destination) }
        }
        let controller = ProjectIntakePanel(session: session)
        intake = controller
        window.beginSheet(controller.panel)
    }

    @objc private func chooseProject() {
        guard canPresent, let runtime else { return }
        storageSettings.chooseProject(runtime: runtime) { [weak self] _, workspace in
            self?.switchProject(.restore(workspace))
        }
    }

    private func chooseRecoveryProject(excluding failed: URL?) {
        guard canPresent, let runtime else { return }
        storageSettings.chooseProject(runtime: runtime, recovering: true, excluding: failed) { [weak self] id, workspace in
            self?.switchProject(.registered(id, workspace, allowFallback: false))
        }
    }

    @objc private func chooseWorkspace() {
        guard canPresent else { return }
        let picker = NSOpenPanel()
        picker.title = localized("choose")
        picker.prompt = localized("open")
        picker.message = localized("location.detail")
        picker.canChooseDirectories = true
        picker.canChooseFiles = false
        picker.canCreateDirectories = false
        picker.allowsMultipleSelection = false
        picker.directoryURL = requested?.deletingLastPathComponent() ?? FileManager.default.homeDirectoryForCurrentUser
        picker.beginSheetModal(for: window) { [weak self] result in
            if result == .OK, let url = picker.url { self?.switchProject(.select(url)) }
        }
    }

    @objc private func retryWorkspace() {
        if canPresent { open(requestedLaunch) }
    }

    private func moveStorage(_ plan: StoragePlan) {
        guard !starting, !storageBusy, let runtime else { return }
        movingStorage = true
        let resume = requestedLaunch
        let worker = child
        stop()
        showStatus("storage.moving", retry: false)

        let perform = { [weak self] in
            StorageProcess.run(.move(plan), runtime: runtime) { [weak self] reply in
                guard let self else { return }
                self.movingStorage = false
                self.open(resume)
                self.storageSettings.showMoveResult(reply, plan: plan)
            }
        }
        // Closing the lifetime pipe drains in-flight project writes before the copy.
        if let worker { worker.waitForExit(perform) }
        else { perform() }
    }

    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        if menuItem.action == #selector(showWorktrees) {
            return canPresent && serverURL != nil && last?.projectId != nil && runtime != nil
        }
        if menuItem.action == #selector(confirmProjectUpgrade) {
            return workspaceForUpgrade != nil && runtime != nil
        }
        if menuItem.action == #selector(exportReviewedPatch) {
            return selectionForReviewedPatch != nil
        }
        return true
    }

    private var selectionForReviewedPatch: ReviewedPatchExport.Selection? {
        guard canPresent, reviewedPatchRequest == nil else { return nil }
        return ReviewedPatchExport.Selection(workbench: webView?.url, launch: serverURL)
    }

    @objc private func exportReviewedPatch() {
        guard let selection = selectionForReviewedPatch, let web = webView else { return }
        let request = UUID()
        reviewedPatchRequest = request
        web.callAsyncJavaScript(ReviewedPatchExport.request, arguments: selection.arguments, in: nil,
                                in: .defaultClient) { [weak self, weak web] result in
            guard let self, self.reviewedPatchRequest == request else { return }
            self.reviewedPatchRequest = nil
            guard let web, self.webView === web, self.selectionForReviewedPatch == selection else { return }
            let reply = try? result.get()
            guard let attachment = ReviewedPatchExport.Attachment(reply) else {
                self.showPatchExportProblem((reply as? String == "missing") ? "missing" : "fetch")
                return
            }

            let panel = NSSavePanel()
            panel.title = localized("patch.export.title")
            panel.prompt = localized("patch.export.action")
            panel.message = localized("patch.export.status.\(attachment.status.rawValue)")
            panel.nameFieldStringValue = attachment.filename
            if let type = UTType(filenameExtension: "patch", conformingTo: .data) {
                panel.allowedContentTypes = [type]
                panel.allowsOtherFileTypes = false
            }
            panel.canCreateDirectories = true
            self.reviewedPatchRequest = request
            panel.beginSheetModal(for: self.window) { [weak self, weak web] response in
                guard let self, self.reviewedPatchRequest == request else { return }
                self.reviewedPatchRequest = nil
                guard response == .OK, let destination = panel.url, let web, self.webView === web,
                      ReviewedPatchExport.Selection(workbench: web.url, launch: self.serverURL) == selection
                else { return }
                do {
                    try attachment.save(to: destination)
                } catch CocoaError.fileWriteFileExists {
                    self.showPatchExportProblem("exists")
                } catch {
                    self.showPatchExportProblem("write")
                }
            }
        }
    }

    private func showPatchExportProblem(_ reason: String) {
        let sheet = NSAlert()
        sheet.alertStyle = .warning
        sheet.messageText = localized("patch.export.error.title")
        sheet.informativeText = localized("patch.export.error.\(reason)")
        sheet.beginSheetModal(for: window)
    }

    @objc private func confirmProjectUpgrade() {
        guard let workspace = workspaceForUpgrade, let worker = child, let runtime else { return }
        let sheet = NSAlert()
        sheet.messageText = localized("upgrade.confirm.title")
        sheet.informativeText = String(format: localized("upgrade.confirm.detail"), workspace.path)
        sheet.addButton(withTitle: localized("cancel"))
        sheet.addButton(withTitle: localized("upgrade.action"))
        sheet.beginSheetModal(for: window) { [weak self, weak worker] response in
            guard response == .alertSecondButtonReturn, let self, let worker,
                  self.child === worker, self.requested == workspace else { return }
            self.upgradeProject(workspace, runtime: runtime)
        }
    }

    private func upgradeProject(_ workspace: URL, runtime: URL) {
        upgradingProject = true
        let worker = child
        stop()
        showStatus("upgrade.running", retry: false)
        let perform = { [weak self] in
            StorageProcess.run(.upgrade(workspace), runtime: runtime) { [weak self] reply in
                guard let self else { return }
                self.upgradingProject = false
                self.open(.restore(workspace))
                self.showUpgradeResult(reply)
            }
        }
        if let worker { worker.waitForExit(perform) }
        else { perform() }
    }

    private func showUpgradeResult(_ reply: StorageReply?) {
        let sheet = NSAlert()
        if reply?.isReady == true {
            sheet.messageText = localized("upgrade.complete.title")
            if let backup = reply?.backupURL {
                sheet.informativeText = String(format: localized("upgrade.complete.detail"), backup.path)
            } else {
                sheet.informativeText = localized("upgrade.current.detail")
            }
        } else {
            sheet.alertStyle = .warning
            sheet.messageText = localized("upgrade.failed.title")
            switch reply?.code {
            case "upgrade-backup": sheet.informativeText = localized("upgrade.backup.detail")
            case "upgrade-unsupported": sheet.informativeText = localized("upgrade.unsupported.detail")
            case "login-missing", "login-invalid", "upgrade-login":
                sheet.informativeText = localized("upgrade.login.detail")
            default: sheet.informativeText = localized("upgrade.failed.detail")
            }
        }
        sheet.beginSheetModal(for: window, completionHandler: nil)
    }

    private func showStatus(_ key: String, retry: Bool, failedWorkspace: URL? = nil) {
        window.subtitle = ""
        let presentation = StatusPresentation.of(key, canRetry: retry)
        let actions: [StatusScreen.Action] = presentation.actions.compactMap { action in
            switch action {
            case .retry:
                return StatusScreen.Action(title: localized("retry")) { [weak self] in self?.retryWorkspace() }
            case .chooseFolder:
                guard !storageBusy else { return nil }
                return StatusScreen.Action(title: localized("choose")) { [weak self] in self?.chooseWorkspace() }
            case .chooseProject:
                return StatusScreen.Action(title: localized("projects.recovery.choose")) { [weak self] in
                    self?.chooseRecoveryProject(excluding: failedWorkspace)
                }
            case .openLibrary:
                guard !storageBusy else { return nil }
                return StatusScreen.Action(title: localized("library.open")) { [weak self] in
                    if self?.canPresent == true { self?.open(.library) }
                }
            case .quit:
                return StatusScreen.Action(title: localized("quit")) { NSApp.terminate(nil) }
            }
        }
        // Paths and codes help support, not the researcher, so they stay behind Show Details.
        let details = presentation.kind == .problem
            ? ([requested?.path, "\(localized("details.code")) \(key)"].compactMap { $0 }.joined(separator: "\n"))
            : nil
        window.contentView = StatusScreen(StatusScreen.Content(
            title: localized("\(key).title"), detail: localized("\(key).detail"), presentation: presentation,
            actions: actions, details: details, showDetails: localized("details.show"),
            hideDetails: localized("details.hide"), copyDetails: localized("details.copy"),
            icon: NSApp.applicationIconImage
        ))
    }

    private func switchProject(_ launch: WorkbenchLaunch, completion: @escaping (Bool) -> Void = { _ in }) {
        guard canPresent else { completion(false); return }
        if webView != nil, (launch.projectId != nil && launch.projectId == last?.projectId) ||
            (launch.location != nil && launch.location == requested) {
            completion(true)
            return
        }
        guard let web = webView else {
            guard proofSwitchRecovery == nil else { completion(false); return }
            completion(true)
            open(launch)
            return
        }
        resolvingProject = true
        web.callAsyncJavaScript("return JSON.stringify(window.trellinProofEdits);",
                                arguments: [:], in: nil, in: .page) { [weak self, weak web] result in
            guard let self else { completion(false); return }
            self.resolvingProject = false
            guard let web, self.webView === web, self.canPresent else { completion(false); return }
            guard let edits = ProjectSwitchEdits(try? result.get()) else {
                let sheet = NSAlert()
                sheet.messageText = localized("projects.switch.check")
                sheet.addButton(withTitle: localized("cancel"))
                sheet.beginSheetModal(for: self.window) { _ in completion(true) }
                return
            }
            if edits.isEmpty {
                completion(true)
                self.open(launch)
                return
            }
            let sheet = NSAlert()
            sheet.messageText = localized("projects.switch.unsaved")
            sheet.informativeText = localized("projects.switch.detail")
            sheet.addButton(withTitle: localized("cancel")).keyEquivalent = "\u{1b}"
            sheet.addButton(withTitle: localized("projects.switch.discard"))
            sheet.beginSheetModal(for: self.window) { [weak self, weak web] response in
                completion(true)
                guard response == .alertSecondButtonReturn, let self, let web, self.webView === web else { return }
                self.proofSwitchRecovery = ProjectSwitchRecovery(original: self.requestedLaunch, destination: launch, edits: edits)
                self.open(launch)
            }
        }
    }

    private func recoverProofEdits() -> Bool {
        guard let original = proofSwitchRecovery?.failed() else { return false }
        open(original)
        return true
    }

    private func showRecoveredProofEdits(retry destination: WorkbenchLaunch) {
        let sheet = NSAlert()
        sheet.messageText = localized("projects.switch.failed")
        sheet.informativeText = localized("projects.switch.restored")
        sheet.addButton(withTitle: localized("storage.done"))
        if case .newManaged = destination { sheet.addButton(withTitle: localized("retry")) }
        sheet.beginSheetModal(for: window) { [weak self] response in
            if response == .alertSecondButtonReturn { self?.switchProject(destination) }
        }
    }

    private func open(_ launch: WorkbenchLaunch) {
        let worker = child
        stop()
        requested = launch.location
        requestedLaunch = launch
        guard let runtime else {
            showStatus("install", retry: false)
            return
        }
        showStatus("loading", retry: false)
        starting = true
        let start = { [weak self] in
            guard let self, self.starting else { return }
            self.start(launch, runtime: runtime)
        }
        // The previous workbench can still hold a library lease while draining.
        if let worker { worker.waitForExit(start) }
        else { start() }
    }

    private func start(_ launch: WorkbenchLaunch, runtime: URL) {
        let process = WorkbenchProcess()
        child = process
        do {
            try process.start(runtime: runtime, launch: launch, onReady: { [weak self, weak process] result in
                guard let self, let process, self.child === process else { return }
                self.starting = false
                if let result, result.matches(launch), let url = result.sessionURL, let opened = result.workspaceURL {
                    let reopened = result.reopenedLibrary
                    if let recovery = self.proofSwitchRecovery {
                        if recovery.returning && !recovery.restores(result) {
                            self.stop()
                            self.showStatus("projects.switch.recovery", retry: true)
                            return
                        }
                        if reopened && !recovery.returning {
                            _ = self.recoverProofEdits()
                            return
                        }
                    }
                    let edits = self.proofSwitchRecovery.flatMap { $0.restores(result) ? $0.edits : nil }
                    LegacyPreferencesMigration.complete(in: self.defaults)
                    self.requested = opened
                    self.requestedLaunch = result.project_id.map { .registered($0, opened) } ?? .restore(opened)
                    self.last = LastWorkspace(path: opened.path, projectId: result.project_id, position: result.position)
                    self.showWorkbench(url: url, workspace: opened, name: result.name,
                                       leanMissing: result.warnings?.contains("lean") == true, edits: edits)
                    if reopened { self.showReopenNotice() }
                } else {
                    if self.recoverProofEdits() { return }
                    self.stop()
                    if self.proofSwitchRecovery != nil {
                        self.showStatus("projects.switch.recovery", retry: true)
                        return
                    }
                    let failure = result?.failure ?? .startup
                    self.showStatus(failure.rawValue, retry: failure.canRetry,
                                    failedWorkspace: result?.workspaceURL ?? self.requested)
                }
            }, onExit: { [weak self, weak process] in
                guard let self, let process, self.child === process, !self.starting else { return }
                if self.recoverProofEdits() { return }
                self.stop()
                self.showStatus("disconnected", retry: true)
            })
        } catch {
            stop()
            if recoverProofEdits() { return }
            showStatus("install", retry: false)
            return
        }
        guard launch.isRestore else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 25) { [weak self, weak process] in
            guard let self, let process, self.child === process, self.starting else { return }
            if self.recoverProofEdits() { return }
            self.stop()
            self.showStatus("timeout", retry: true)
        }
    }

    private func showWorkbench(url: URL, workspace: URL, name: String?, leanMissing: Bool, edits: ProjectSwitchEdits?) {
        serverURL = url
        let folderName = workspace.lastPathComponent == "Trellin"
            ? workspace.deletingLastPathComponent().lastPathComponent : workspace.lastPathComponent
        let projectName = displayProjectName(name ?? folderName)
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.userContentController.addUserScript(WKUserScript(
            source: edits?.script ?? "window.trellinProofEdits = [];", injectionTime: .atDocumentStart, forMainFrameOnly: true
        ))
        configuration.userContentController.add(self, name: bridge)
        configuration.userContentController.add(self, name: upgradeBridge)
        configuration.userContentController.add(self, name: chatSizeBridge)
        configuration.userContentController.add(self, name: atlasBoxBridge)
        configuration.userContentController.add(self, name: workPinsBridge)
        configuration.userContentController.add(self, name: tabsBridge)
        configuration.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: projectsBridge)
        if let encoded = try? JSONEncoder().encode(projectName), let value = String(data: encoded, encoding: .utf8) {
            configuration.userContentController.addUserScript(WKUserScript(
                source: "window.trellinProjectName = \(value);", injectionTime: .atDocumentStart, forMainFrameOnly: true
            ))
        }
        if let size = validatedChatSize(defaults.dictionary(forKey: chatSizeKey)),
           let encoded = try? JSONEncoder().encode(size), let value = String(data: encoded, encoding: .utf8) {
            configuration.userContentController.addUserScript(WKUserScript(
                source: "window.trellinAgentChatSize = \(value);", injectionTime: .atDocumentStart, forMainFrameOnly: true
            ))
        }
        if let projectKey = last?.projectId?.uuidString.lowercased(),
           let boxes = defaults.dictionary(forKey: atlasBoxKey),
           let box = AtlasBoxPreference.validated(boxes[projectKey]),
           let encoded = try? JSONEncoder().encode(box), let value = String(data: encoded, encoding: .utf8) {
            configuration.userContentController.addUserScript(WKUserScript(
                source: "window.trellinAtlasBox = \(value);", injectionTime: .atDocumentStart, forMainFrameOnly: true
            ))
        }
        if let projectKey = last?.projectId?.uuidString.lowercased(),
           let stored = defaults.dictionary(forKey: workPinsKey),
           let pins = WorkPinsPreference.validated(stored[projectKey]),
           let encoded = try? JSONEncoder().encode(pins), let value = String(data: encoded, encoding: .utf8) {
            configuration.userContentController.addUserScript(WKUserScript(
                source: "window.trellinWorkPins = \(value);", injectionTime: .atDocumentStart, forMainFrameOnly: true
            ))
        }
        if let projectKey = last?.projectId?.uuidString.lowercased(),
           let storedTabs = defaults.dictionary(forKey: tabsKey),
           let rawTabs = storedTabs[projectKey] as? String {
            configuration.userContentController.addUserScript(WKUserScript(
                source: "window.trellinWorkbenchTabs = \(rawTabs);", injectionTime: .atDocumentStart, forMainFrameOnly: true
            ))
        }
        if let position = last?.position {
            configuration.userContentController.addUserScript(WKUserScript(
                source: position.script, injectionTime: .atDocumentStart, forMainFrameOnly: true
            ))
        }
        let web = WKWebView(frame: .zero, configuration: configuration)
        web.allowsBackForwardNavigationGestures = true
        web.underPageBackgroundColor = Self.windowSurface
        web.navigationDelegate = self
        web.uiDelegate = self
        webView = web
        window.subtitle = leanMissing ? localized("lean") : projectName
        window.contentView = web
        web.load(URLRequest(url: url))
    }

    /// A quiet notice over the workbench: the last project could not be reopened, so the library opened.
    private func showReopenNotice() {
        guard let web = webView else { return }
        noticeView?.removeFromSuperview()
        let symbol = NSImageView(image: NSImage(systemSymbolName: "arrow.uturn.backward.circle",
                                                accessibilityDescription: nil) ?? NSImage())
        symbol.contentTintColor = .secondaryLabelColor
        symbol.symbolConfiguration = .init(pointSize: 15, weight: .regular)
        let text = NSTextField(wrappingLabelWithString: localized("reopen.notice"))
        text.font = .systemFont(ofSize: 13)
        text.textColor = .labelColor
        text.preferredMaxLayoutWidth = 380
        let open = NSButton(title: localized("projects.open"), target: self, action: #selector(chooseProject))
        open.bezelStyle = .rounded
        let dismiss = NSButton(image: NSImage(systemSymbolName: "xmark", accessibilityDescription: localized("notice.dismiss"))
                               ?? NSImage(), target: self, action: #selector(dismissNotice))
        dismiss.isBordered = false
        dismiss.contentTintColor = .secondaryLabelColor
        dismiss.toolTip = localized("notice.dismiss")
        let row = NSStackView(views: [symbol, text, open, dismiss])
        row.orientation = .horizontal
        row.alignment = .centerY
        row.spacing = 10
        row.edgeInsets = NSEdgeInsets(top: 10, left: 14, bottom: 10, right: 10)
        row.translatesAutoresizingMaskIntoConstraints = false
        let banner = NSVisualEffectView()
        banner.material = .popover
        banner.state = .active
        banner.wantsLayer = true
        banner.layer?.cornerRadius = 10
        banner.layer?.masksToBounds = true
        banner.translatesAutoresizingMaskIntoConstraints = false
        banner.setAccessibilityRole(.group)
        banner.setAccessibilityLabel(localized("reopen.notice"))
        banner.addSubview(row)
        web.addSubview(banner)
        NSLayoutConstraint.activate([
            row.leadingAnchor.constraint(equalTo: banner.leadingAnchor),
            row.trailingAnchor.constraint(equalTo: banner.trailingAnchor),
            row.topAnchor.constraint(equalTo: banner.topAnchor),
            row.bottomAnchor.constraint(equalTo: banner.bottomAnchor),
            banner.centerXAnchor.constraint(equalTo: web.centerXAnchor),
            banner.bottomAnchor.constraint(equalTo: web.bottomAnchor, constant: -20),
            banner.widthAnchor.constraint(lessThanOrEqualTo: web.widthAnchor, constant: -32),
        ])
        noticeView = banner
        NSAccessibility.post(element: banner, notification: .announcementRequested,
                             userInfo: [.announcement: localized("reopen.notice"), .priority: NSAccessibilityPriorityLevel.high.rawValue])
    }

    @objc private func dismissNotice() {
        noticeView?.removeFromSuperview()
        noticeView = nil
    }

    private func stop() {
        if starting && requestedLaunch.isRestore { child?.cancelStartup() }
        else { child?.stop() }
        child = nil
        starting = false
        reviewedPatchRequest = nil
        serverURL = nil
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: bridge)
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: upgradeBridge)
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: chatSizeBridge)
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: atlasBoxBridge)
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: workPinsBridge)
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: tabsBridge)
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: projectsBridge, contentWorld: .page)
        webView?.stopLoading()
        webView = nil
        noticeView = nil
    }

    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard web === webView, let destination = action.request.url, let serverURL else {
            decisionHandler(.cancel)
            return
        }
        if action.navigationType == .linkActivated, action.targetFrame?.isMainFrame ?? true,
           trusted(action.sourceFrame), ReleaseNotesLink.isOfficial(destination) {
            decisionHandler(.cancel)
            NSWorkspace.shared.open(destination)
            return
        }
        guard action.targetFrame?.isMainFrame == true,
              destination.scheme == serverURL.scheme, destination.host == serverURL.host,
              destination.port == serverURL.port, destination.user == nil, destination.password == nil
        else { decisionHandler(.cancel); return }
        decisionHandler(.allow)
    }

    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
        guard web === webView, let recovery = proofSwitchRecovery else { return }
        proofSwitchRecovery = nil
        if recovery.returning { showRecoveredProofEdits(retry: recovery.destination) }
    }

    private func workbenchNavigationFailed(_ web: WKWebView) {
        guard web === webView, !recoverProofEdits() else { return }
        stop()
        showStatus("disconnected", retry: true)
    }

    func webViewWebContentProcessDidTerminate(_ web: WKWebView) { workbenchNavigationFailed(web) }

    func webView(_ web: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        workbenchNavigationFailed(web)
    }

    func webView(_ web: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        workbenchNavigationFailed(web)
    }

    func webView(_ web: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard web === webView, trusted(frame), window.attachedSheet == nil else {
            completionHandler(nil)
            return
        }
        let picker = NSOpenPanel()
        picker.canChooseFiles = true
        picker.canChooseDirectories = false
        picker.allowsMultipleSelection = false
        picker.allowedContentTypes = [.plainText] + ["md", "lean"].compactMap { UTType(filenameExtension: $0) }
        if let requested {
            picker.directoryURL = requested.lastPathComponent == "Trellin" ? requested.deletingLastPathComponent() : requested
        }
        picker.beginSheetModal(for: window) { [weak self, weak web] result in
            guard let self, let web, web === self.webView, result == .OK else {
                completionHandler(nil)
                return
            }
            completionHandler(picker.urls)
        }
    }

    private func trusted(_ frame: WKFrameInfo) -> Bool {
        guard frame.isMainFrame, let serverURL else { return false }
        let origin = frame.securityOrigin
        return origin.protocol == serverURL.scheme && origin.host == serverURL.host && origin.port == serverURL.port
    }

    private func validatedChatSize(_ value: Any?) -> [String: Int]? {
        guard let size = value as? [String: Int], size.count == 2,
              let width = size["width"], (280...4096).contains(width),
              let height = size["height"], (180...4096).contains(height) else { return nil }
        return size
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.webView === webView, trusted(message.frameInfo) else { return }
        if message.name == upgradeBridge {
            if message.body as? String == "confirm" { confirmProjectUpgrade() }
            return
        }
        if message.name == chatSizeBridge {
            if let size = validatedChatSize(message.body) { defaults.set(size, forKey: chatSizeKey) }
            return
        }
        if message.name == atlasBoxBridge {
            guard let projectKey = last?.projectId?.uuidString.lowercased() else { return }
            var boxes = defaults.dictionary(forKey: atlasBoxKey) ?? [:]
            if message.body is NSNull {
                boxes.removeValue(forKey: projectKey)
            } else if let box = AtlasBoxPreference.validated(message.body) {
                boxes[projectKey] = box
            } else {
                return
            }
            defaults.set(boxes, forKey: atlasBoxKey)
            return
        }
        if message.name == tabsBridge {
            guard let projectKey = last?.projectId?.uuidString.lowercased(),
                  let encoded = WorkbenchTabBridge.validated(message.body) else { return }
            var stored = defaults.dictionary(forKey: tabsKey) ?? [:]
            stored[projectKey] = encoded
            defaults.set(stored, forKey: tabsKey)
            return
        }
        if message.name == workPinsBridge {
            guard let projectKey = last?.projectId?.uuidString.lowercased(),
                  let pins = WorkPinsPreference.validated(message.body) else { return }
            var stored = defaults.dictionary(forKey: workPinsKey) ?? [:]
            if pins.isEmpty { stored.removeValue(forKey: projectKey) }
            else { stored[projectKey] = pins }
            defaults.set(stored, forKey: workPinsKey)
            return
        }
        guard message.name == bridge, let position = WorkbenchPosition(message: message.body),
              last?.position != position else { return }
        last?.position = position
        if let projectId = last?.projectId, let runtime {
            StorageProcess.run(.savePosition(projectId, position), runtime: runtime) { _ in }
        }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        let unavailable = "projects-unavailable"
        guard message.name == projectsBridge, let web = message.webView, web === webView, trusted(message.frameInfo),
              let worker = child, let runtime, let request = DesktopProjectsRequest(message: message.body) else {
            replyHandler(nil, unavailable)
            return
        }
        switch request {
        case .list:
            StorageProcess.run(.information, runtime: runtime) { [weak self, weak web, weak worker] reply in
                guard let self, let web, let worker, self.webView === web, self.child === worker,
                      reply?.isReady == true, let projects = reply?.projects else {
                    replyHandler(nil, unavailable)
                    return
                }
                let active = self.last?.projectId
                var result: [String: Any] = ["projects": StorageProject.listed(projects, active: active).map(\.sidebarEntry)]
                if let id = self.last?.projectId { result["activeId"] = id.uuidString.lowercased() }
                replyHandler(result, nil)
            }
        case let .open(id):
            guard canPresent else { replyHandler(nil, unavailable); return }
            if last?.projectId == id { replyHandler(true, nil); return }
            resolvingProject = true
            StorageProcess.run(.resolve(id), runtime: runtime) { [weak self, weak web, weak worker] reply in
                self?.resolvingProject = false
                guard let self, let web, let worker, self.webView === web, self.child === worker,
                      self.canPresent, let workspace = reply?.workspaceURL else {
                    replyHandler(nil, unavailable)
                    return
                }
                self.switchProject(.registered(id, workspace)) { allowed in
                    if allowed { replyHandler(true, nil) }
                    else { replyHandler(nil, unavailable) }
                }
            }
        case let .rename(id, name):
            StorageProcess.run(.rename(id, name), runtime: runtime) { [weak self, weak web] reply in
                guard let self, let web, self.webView === web, reply?.isReady == true else {
                    replyHandler(nil, unavailable)
                    return
                }
                if self.last?.projectId == id, self.window.subtitle != localized("lean") {
                    self.window.subtitle = displayProjectName(name)
                }
                replyHandler(true, nil)
            }
        case let .remove(id):
            // The open project stays in the list; switch to another project first.
            guard last?.projectId != id else { replyHandler(nil, unavailable); return }
            StorageProcess.run(.remove(id), runtime: runtime) { [weak self, weak web] reply in
                guard let self, let web, self.webView === web, reply?.isReady == true else {
                    replyHandler(nil, unavailable)
                    return
                }
                replyHandler(true, nil)
            }
        case .newProject, .folder, .storage:
            guard canPresent else { replyHandler(nil, unavailable); return }
            switch request {
            case .newProject: newProject()
            case .storage: showStorage()
            default: chooseWorkspace()
            }
            replyHandler(true, nil)
        }
    }
}
