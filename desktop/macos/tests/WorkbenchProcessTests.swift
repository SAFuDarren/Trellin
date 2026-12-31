import Foundation

func localized(_ key: String) -> String { key }

@main
struct WorkbenchProcessTests {
    @MainActor static func main() throws {
        try readiness()
        try readLiveService()
        try startFailures()
        try launchDestination()
        try storageProtocol()
        try projectSidebarProtocol()
        try storageDestinationAliases()
        try storageReplyBounds()
        try position()
        atlasBoxPreference()
        workPinsPreference()
        workbenchTabBridge()
        try projectPositions()
        try legacyPreferencesMigration()
        environment()
        releaseNotesLinks()
        try statusScreens()
        try projectSwitchEdits()
        try recoveryProjectPicker()
        try reviewedPatchExport()
        try nativeIntake()
        try nativeWorktrees()
        print("19 Trellin native boundary checks passed.")
    }

    @MainActor private static func nativeWorktrees() throws {
        let project = UUID(), revision = UUID()
        var commands = [StorageCommand]()
        var complete: ((StorageReply?) -> Void)?
        var revealed = [URL]()
        let session = ProjectWorktreesSession(project: project, run: { command, finish in
            commands.append(command)
            complete = finish
        }, reveal: { revealed.append($0) })

        func reply(_ body: [String: Any], status: String = "ready") throws {
            let envelope: [String: Any] = ["version": 1, "status": status]
            let encoded = try JSONSerialization.data(withJSONObject: envelope.merging(body) { _, value in value })
            complete?(try JSONDecoder().decode(StorageReply.self, from: encoded))
        }

        func payload() throws -> [String: String] {
            try JSONSerialization.jsonObject(with: commands.last!.body!) as! [String: String]
        }

        session.reload()
        precondition(commands.last?.arguments.suffix(2) == ["--storage-worktrees", project.uuidString.lowercased()])
        try reply(["worktrees": ["revision": revision.uuidString, "folder": "Fixture", "items": []]])
        session.label = "  Parallel proof  "
        session.create()
        let first = try payload()
        precondition(first["label"] == "Parallel proof" && first["expected_revision"] == revision.uuidString.lowercased())
        precondition(commands.last?.arguments.suffix(2) == ["--storage-worktree", project.uuidString.lowercased()])
        complete?(nil)
        precondition(session.retryingCreate && revealed.isEmpty)
        session.create()
        let repeated = try payload()
        precondition(repeated == first)
        let id = UUID(uuidString: first["worktree_id"]!)!
        try reply(["worktree": ["id": id.uuidString, "state": "clean", "directory": "/fixture/checkout"]])
        let rows = [["id": id.uuidString, "label": "Parallel proof", "state": "ready"]]
        try reply(["worktrees": ["revision": revision.uuidString, "folder": "Fixture", "items": rows]])
        precondition(!session.retryingCreate && session.label.isEmpty && session.listing?.items.count == 1)
        let item = session.listing!.items[0]
        session.act(.remove, on: item)
        try reply(["code": "worktree-has-changes"], status: "error")
        precondition(session.errorKey == "worktrees.error.changes" && session.listing?.items.count == 1)
        session.act(.inspect, on: item)
        precondition(revealed.isEmpty)
        try reply(["worktree": ["id": id.uuidString, "state": "changed", "directory": "/fixture/checkout"]])
        precondition(revealed.map(\.path) == ["/fixture/checkout"])
    }

    private static func projectSwitchEdits() throws {
        let original = UUID(), unrelated = UUID(), claim = UUID()
        let origin = URL(fileURLWithPath: "/fixture/original", isDirectory: true)
        let source = "Fixture draft <with HTML>\nSecond line."
        let payload = try JSONSerialization.data(withJSONObject: [[
            "claimId": claim.uuidString, "nodeId": "goal:" + claim.uuidString.lowercased(),
            "text": source, "baseRevision": "d6c6b894-7aa5-4f13-a5b6-93db544dbac0",
        ]])
        let edits = ProjectSwitchEdits(String(decoding: payload, as: UTF8.self))!
        precondition(!edits.isEmpty)
        let scriptPayload = String(edits.script.dropFirst("window.trellinProofEdits = ".count).dropLast())
        let roundTrip = try JSONSerialization.jsonObject(with: Data(scriptPayload.utf8)) as! [[String: String]]
        precondition(roundTrip[0]["text"] == source)
        precondition(roundTrip[0]["baseRevision"] == "d6c6b894-7aa5-4f13-a5b6-93db544dbac0")
        precondition(ProjectSwitchEdits("[]")!.isEmpty)
        precondition(ProjectSwitchEdits("[{}]") == nil)

        let destination = WorkbenchLaunch.newManaged("Fixture")
        var recovery = ProjectSwitchRecovery(original: .registered(original, origin), destination: destination, edits: edits)
        precondition(recovery.destination.arguments == destination.arguments)
        func readiness(_ project: UUID, _ path: String) throws -> WorkbenchReadiness {
            let body = try JSONSerialization.data(withJSONObject: [
                "version": 1, "status": "ready", "project_id": project.uuidString, "workspace": path,
            ])
            return try JSONDecoder().decode(WorkbenchReadiness.self, from: body)
        }

        let exact = try readiness(original, origin.path)
        let wrongProject = try readiness(unrelated, origin.path)
        let wrongPath = try readiness(original, "/fixture/other")
        precondition(!recovery.restores(exact))
        precondition(recovery.failed()?.projectId == original)
        precondition(recovery.restores(exact))
        precondition(!recovery.restores(wrongProject))
        precondition(!recovery.restores(wrongPath))
        precondition(recovery.failed() == nil)
    }

    private static func recoveryProjectPicker() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        func project(_ folder: String, missing: Bool = false) throws -> StorageProject {
            let url = root.appendingPathComponent(folder, isDirectory: true)
            if !missing { try FileManager.default.createDirectory(at: url, withIntermediateDirectories: false) }
            let payload = try JSONSerialization.data(withJSONObject: [
                "id": UUID().uuidString, "name": "Synthetic project", "path": url.path,
            ])
            return try JSONDecoder().decode(StorageProject.self, from: payload)
        }

        let failed = try project("unavailable-version")
        let alternative = try project("usable")
        let missing = try project("missing", missing: true)
        precondition(StatusPresentation.of("schema", canRetry: false).actions == [.chooseProject])
        let choices = StorageProject.recoveryChoices([failed, alternative, missing], excluding: failed.workspace)
        precondition(choices.map(\.id) == [alternative.id])
        precondition(StorageProject.recoveryChoices([failed, missing], excluding: failed.workspace).isEmpty)
        let exact = WorkbenchLaunch.registered(alternative.id, alternative.workspace!, allowFallback: false)
        precondition(exact.arguments.suffix(2) == ["--open-registered-project", alternative.id.uuidString.lowercased()])
        let fallbackData = try JSONSerialization.data(withJSONObject: [
            "version": 1, "status": "ready", "project_id": failed.id.uuidString,
            "workspace": failed.path, "reopen_failed": "storage-project",
        ])
        let wrong = try JSONDecoder().decode(WorkbenchReadiness.self, from: fallbackData)
        precondition(!wrong.matches(exact))
        precondition(wrong.matches(.registered(alternative.id, alternative.workspace!)))
    }

    private final class IntakeFixture {
        var commands = [IntakeCommand]()
        var completions = [(IntakeReply?) -> Void]()
        var destinations = [WorkbenchLaunch?]()
        var cancellations = 0
        lazy var session = ProjectIntakeSession(run: { command, callback in
            self.commands.append(command)
            self.completions.append(callback)
            return { self.cancellations += 1 }
        }, finish: { self.destinations.append($0) })

        func reply(_ action: IntakeCommand.Action, _ fields: [String: Any]) throws {
            precondition(commands.last?.action == action)
            let envelope = ["version": 1, "status": "ready"] as [String: Any]
            let bytes = try JSONSerialization.data(withJSONObject: envelope.merging(fields) { _, new in new })
            completions.last!(try JSONDecoder().decode(IntakeReply.self, from: bytes))
        }

        func body() throws -> [String: Any] {
            try JSONSerialization.jsonObject(with: commands.last!.body!) as! [String: Any]
        }
    }

    private static func nativeIntake() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("trellin-intake-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: dir) }
        let root = dir.resolvingSymlinksInPath()
        let identity: [String: Any] = ["inode": 43, "device": 1, "birth_time_ns": NSNull()]
        let selection: [String: Any] = ["root": root.path, "workspace": NSNull(), "identity": identity]
        let project: [String: Any] = ["id": UUID().uuidString, "name": "Synthetic project", "path": root.path]
        let pdf = root.appendingPathComponent("paper.pdf")
        let f = IntakeFixture(), s = f.session
        s.choose(.paper, url: pdf)
        try f.reply(.inspect, ["selection": selection])
        precondition(f.commands.map(\.action) == [.inspect, .preview])
        let request = try f.body()
        precondition(request["references"] as? [[String: String]] == [["path": "paper.pdf"]])
        precondition((request["identity"] as? [String: Any])?["birth_time_ns"] is NSNull)
        let sha = String(repeating: "a", count: 64)
        let pin = ["path": "paper.pdf", "sha256": sha]
        let source = ["path": "paper.pdf", "sha256": sha, "page_count": 3, "pages_included_through": 2] as [String: Any]
        let file = source.merging(["status": "available", "pages": [["page": 2, "text": "Synthetic wording"]]]) { a, _ in a }
        try f.reply(.preview, ["files": [file]])
        try f.reply(.models, ["models": ["fixture-local"]])
        precondition(s.stage == .preview && f.commands.last?.action == .models)
        s.generate()
        let outgoing = try f.body()
        precondition(outgoing["references"] as? [[String: String]] == [pin] && outgoing["model"] as? String == "fixture-local")
        let origin = ["path": "paper.pdf", "sha256": sha, "page": 2, "quote": "wording"] as [String: Any]
        let items = ["i1", "i2"].map { ["id": $0, "kind": "definition", "label": "Original", "source": origin] as [String: Any] }
        let links = [["from": "i2", "to": "i1", "kind": "suggested_dependency"]]
        try f.reply(.draft, ["draft": ["title": "Initial", "question": "Initial?", "sources": [source],
                                        "items": items, "links": links] as [String: Any]])
        s.title = "Edited"; s.question = "Edited question?"; s.items[0].label = "Edited definition"
        s.keepItem("i2", false)
        precondition(s.keptLinks.isEmpty)
        s.confirm()
        let frozen = f.commands.last!.body!
        let confirmed = try f.body()
        let draft = confirmed["draft"] as! [String: Any]
        precondition(confirmed["mode"] as? String == "paper" && UUID(uuidString: confirmed["operation_id"] as! String) != nil)
        precondition(draft["title"] as? String == "Edited" && draft["question"] as? String == "Edited question?")
        precondition((draft["items"] as! [[String: Any]]).first?["label"] as? String == "Edited definition")
        precondition((draft["links"] as! [Any]).isEmpty && (draft["items"] as! [Any]).count == 1)
        let delayed = f.completions.last!
        s.cancel(); s.confirm()
        precondition(f.destinations.isEmpty && s.busy && f.commands.filter { $0.action == .confirm }.count == 1)
        delayed(nil)
        precondition(s.notice == "intake.confirmFailed" && f.destinations.isEmpty)
        s.confirm()
        precondition(f.commands.last?.body == frozen)
        delayed(nil)
        precondition(s.busy)
        try f.reply(.confirm, ["project": project])
        precondition(f.destinations.count == 1 && f.destinations[0]?.projectId?.uuidString == project["id"] as? String)

        let linked = IntakeFixture()
        linked.session.choose(.folder, url: root)
        try linked.reply(.inspect, ["selection": selection])
        try linked.reply(.candidates, ["project": project, "candidates": [], "truncated": false])
        precondition(linked.session.stage == .existing && linked.destinations.isEmpty)
        linked.session.reopen()
        precondition(linked.destinations.count == 1 && linked.commands.count == 2)

        let folder = IntakeFixture()
        folder.session.choose(.folder, url: root)
        try folder.reply(.inspect, ["selection": selection])
        folder.completions.last!(nil) // Earlier backend without suggestions still supports explicit selection.
        precondition(folder.session.notice == "intake.more")
        folder.session.add([root.deletingLastPathComponent().appendingPathComponent("outside.md")])
        precondition(folder.session.checked.isEmpty)
        folder.session.add([root.appendingPathComponent("selected.md")])
        folder.session.preview()
        let selected = try folder.body()
        precondition(selected["references"] as? [[String: String]] == [["path": "selected.md"]])
        try folder.reply(.preview, ["status": "error", "code": "intake-changed"])
        precondition(folder.session.stage == .stale && folder.destinations.isEmpty)
        folder.session.restart()
        folder.session.choose(.folder, url: root)
        folder.session.cancel()
        try folder.reply(.inspect, ["selection": selection])
        precondition(!folder.session.active && folder.cancellations == 1 && folder.destinations.count == 1)
        precondition(folder.commands.last?.action == .inspect)

        let staleConfirm = IntakeFixture()
        staleConfirm.session.choose(.folder, url: root)
        try staleConfirm.reply(.inspect, ["selection": selection])
        try staleConfirm.reply(.candidates, ["candidates": [["path": "paper.pdf"]], "truncated": false])
        precondition(staleConfirm.session.checked.isEmpty)
        staleConfirm.session.check("paper.pdf", keep: true)
        staleConfirm.session.preview()
        try staleConfirm.reply(.preview, ["files": [file]])
        try staleConfirm.reply(.models, ["models": ["fixture-local"]])
        staleConfirm.session.generate()
        try staleConfirm.reply(.draft, ["draft": ["title": "Fixture", "question": "First?", "sources": [source],
                                                  "items": items, "links": links] as [String: Any]])
        staleConfirm.session.confirm()
        let folderRequest = try staleConfirm.body()
        precondition(folderRequest["mode"] as? String == "folder")
        try staleConfirm.reply(.confirm, ["status": "error", "code": "intake-changed"])
        precondition(staleConfirm.session.stage == .stale && staleConfirm.destinations.isEmpty)
        let beforeRetry = staleConfirm.commands.count
        staleConfirm.session.confirm()
        precondition(staleConfirm.commands.count == beforeRetry)
        staleConfirm.session.restart()
        precondition(staleConfirm.session.stage == .choose && staleConfirm.session.frozen == nil)

        let manual = IntakeFixture()
        manual.session.choose(.folder, url: root)
        try manual.reply(.inspect, ["selection": selection])
        try manual.reply(.candidates, ["candidates": [["path": "paper.pdf"]], "truncated": false])
        manual.session.check("paper.pdf", keep: true)
        manual.session.preview()
        try manual.reply(.preview, ["files": [file]])
        try manual.reply(.models, ["models": []])
        precondition(manual.session.notice == "intake.noModel")
        manual.session.manual()
        precondition(manual.destinations.isEmpty)
        try manual.reply(.inspect, ["selection": selection])
        precondition(manual.destinations.count == 1 && manual.destinations[0]?.arguments == WorkbenchLaunch.select(root).arguments)

        let unavailable = IntakeFixture()
        unavailable.session.choose(.paper, url: pdf)
        try unavailable.reply(.inspect, ["selection": selection])
        try unavailable.reply(.preview, ["files": [["path": "paper.pdf", "status": "pdf_no_text"]]])
        precondition(unavailable.commands.last?.action == .preview && unavailable.session.models.isEmpty)
        unavailable.session.manual()
        precondition(unavailable.session.stage == .blank && unavailable.destinations.isEmpty)

        precondition(!LauncherCommandLifetime().allowsForcedStop && !IntakeCommand(.confirm).allowsForcedStop)
        precondition(IntakeCommand(.draft).allowsForcedStop)
        let line = Data("{\"version\":1}\n".utf8)
        let echo = StorageProcess.exchange(runtime: URL(fileURLWithPath: "/bin/cat"), arguments: [],
                                           body: line, timeout: 3, lifetime: LauncherCommandLifetime())
        precondition(echo?.0 == line.dropLast() && echo?.1 == 0)
    }

    private static func reviewedPatchExport() throws {
        let task = "bbbbbbbb-1111-4111-8111-bbbbbbbbbbbb"
        let run = "aaaaaaaa-2222-4222-8222-aaaaaaaaaaaa"
        let session = String(repeating: "a", count: 43)
        let origin = "http://127.0.0.1:50123"
        let launch = URL(string: "\(origin)/#session=\(session)")
        let workbench = URL(string: "\(origin)/#agent-work/\(task)")
        let selection = ReviewedPatchExport.Selection(workbench: workbench, launch: launch)
        precondition(selection?.taskID == task && selection?.origin == origin && selection?.session == session)
        for url in [
            "\(origin)/#agent-work", "\(origin)/#agent-work/new/\(task)", "\(origin)/#agent-work/\(task)/",
            "\(origin)/#agent-work/not-a-task", "\(origin)/other#agent-work/\(task)",
            "\(origin)/?task=\(task)#agent-work/\(task)", "http://127.0.0.1:50124/#agent-work/\(task)",
            "http://127.0.0.1.evil.test:50123/#agent-work/\(task)", "http://user@127.0.0.1:50123/#agent-work/\(task)"
        ] {
            precondition(ReviewedPatchExport.Selection(workbench: URL(string: url), launch: launch) == nil)
        }
        precondition(ReviewedPatchExport.Selection(workbench: workbench,
                                                  launch: URL(string: "\(origin)/#session=bad")) == nil)

        let patch = Data("+量子 e\u{301}\r\n".utf8)
        let fields = ["run": run, "source_status": "archived", "patch": patch.base64EncodedString()]
        guard let attachment = ReviewedPatchExport.Attachment(fields) else { preconditionFailure("valid attachment") }
        precondition(attachment.status == .archived && attachment.bytes == patch)
        precondition(attachment.filename == "reviewed-patch-\(run).patch")
        for (key, value) in [
            ("run", "../source"), ("source_status", "unknown"), ("patch", ""),
            ("patch", "bad encoding"), ("patch", Data(repeating: 0, count: ReviewedPatchExport.maxBytes + 1).base64EncodedString())
        ] {
            var invalid = fields
            invalid[key] = value
            precondition(ReviewedPatchExport.Attachment(invalid) == nil)
        }

        let temp = FileManager.default.temporaryDirectory.appendingPathComponent("trellin-patch-test-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: temp, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: temp) }
        let output = temp.appendingPathComponent(attachment.filename)
        try attachment.save(to: output)
        let written = try Data(contentsOf: output)
        precondition(written == patch)

        let competing = Data("Another process has saved this file.".utf8)
        try competing.write(to: output)
        do {
            try attachment.save(to: output)
            preconditionFailure("export overwrote an existing file")
        } catch CocoaError.fileWriteFileExists {}
        let preserved = try Data(contentsOf: output)
        precondition(preserved == competing)

        let invalidDestination = temp.appendingPathComponent("source.txt")
        do {
            try attachment.save(to: invalidDestination)
            preconditionFailure("export wrote a different file type")
        } catch CocoaError.fileWriteInvalidFileName {}
        precondition(!FileManager.default.fileExists(atPath: invalidDestination.path))

        let alias = temp.appendingPathComponent("existing-alias.patch")
        try FileManager.default.createSymbolicLink(at: alias, withDestinationURL: output)
        do {
            try attachment.save(to: alias)
            preconditionFailure("export wrote through an existing symlink")
        } catch CocoaError.fileWriteFileExists {}
        let preservedAlias = try Data(contentsOf: alias)
        precondition(preservedAlias == competing)
    }

    /// #286: every status screen uses one component, and each problem offers an action that leads out of it.
    private static func statusScreens() throws {
        let catalog = { (language: String) throws -> [String: String] in
            let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
                .appendingPathComponent("../Resources/\(language).lproj/Localizable.strings")
            let data = try Data(contentsOf: url)
            return try PropertyListSerialization.propertyList(from: data, format: nil) as! [String: String]
        }
        let english = try catalog("en"), chinese = try catalog("zh-Hans")
        precondition(Set(english.keys) == Set(chinese.keys))
        let keys = WorkbenchStartFailure.allCases.map(\.rawValue) + ["workspace"] + StatusPresentation.progressKeys
        for key in keys {
            for strings in [english, chinese] {
                precondition(strings["\(key).title"] != nil && strings["\(key).detail"] != nil, "missing text for \(key)")
            }
            let failure = WorkbenchStartFailure(rawValue: key)
            let presentation = StatusPresentation.of(key, canRetry: failure?.canRetry ?? false)
            if StatusPresentation.progressKeys.contains(key) {
                precondition(presentation.kind == .progress && presentation.actions.isEmpty)
                continue
            }
            precondition(presentation.symbol != nil, "\(key) has no symbol")
            precondition((1...2).contains(presentation.actions.count), "\(key) needs one primary action and at most one other")
            precondition(Set(presentation.actions).count == presentation.actions.count)
            // A problem that can be retried leads with Try Again; one that cannot never offers it.
            if failure?.canRetry == true { precondition(presentation.actions.first == .retry, "\(key) should lead with retry") }
            else { precondition(!presentation.actions.contains(.retry), "\(key) cannot be retried") }
        }
        precondition(StatusPresentation.of("install", canRetry: false).actions == [.quit])
        // Opening a folder is advanced: only the folder flow itself offers it (#286 review).
        precondition(StatusPresentation.of("project", canRetry: false).actions == [.openLibrary])
        precondition(StatusPresentation.of("postgres", canRetry: true).actions == [.retry])
        precondition(StatusPresentation.of("workspace-occupied", canRetry: false).actions.first == .chooseFolder)
        for strings in [english, chinese] {
            for key in ["library.open", "details.show", "details.hide", "details.copy", "details.code", "retry", "choose", "quit"] {
                precondition(strings[key] != nil, "missing \(key)")
            }
        }
        // #156: everyday recovery instructions name the project and the next step. Only check
        // displayed values. The diagnostic keys and Show Details codes are intentionally unchanged.
        let everyday = keys.flatMap { ["\($0).title", "\($0).detail"] }
            + ["lean", "location.detail", "reopen.notice", "intake.confirmFailed"]
            + english.keys.filter { $0.hasPrefix("upgrade.") || $0.hasPrefix("storage.") }
        let technicalTerms = ["postgres", "pgvector", "database", "research multiplier", "workspace",
                              "schema", "metadata", "数据库", "工作区", "元数据", "迁移版本"]
        for key in Set(everyday) {
            for strings in [english, chinese] {
                let value = strings[key]!.lowercased()
                for term in technicalTerms {
                    precondition(!value.contains(term), "project message \(key) exposes '\(term)'")
                }
                precondition(value.range(of: #"\bv?\d+\.\d+\b"#, options: .regularExpression) == nil,
                             "project message \(key) includes a version number")
            }
        }
        // Readers still need to know which access to arrange and when to back up their work.
        for (key, en, zh) in [
            ("create-postgres.detail", "administrator access", "管理员权限"),
            ("login-invalid.detail", "permission", "权限"),
            ("schema.detail", "back up", "备份"),
            ("upgrade.confirm.detail", "unsaved", "未保存"),
            ("upgrade.login.detail", "owner", "所有者"),
        ] {
            precondition(english[key]!.lowercased().contains(en) && chinese[key]!.contains(zh),
                         "missing recovery requirement for \(key)")
        }
        // #285: no error or notice text mentions the library location or Storage settings.
        let errorKeys = Set(
            WorkbenchStartFailure.allCases.flatMap { ["\($0.rawValue).title", "\($0.rawValue).detail"] }
                + ["reopen.notice"]
                + english.keys.filter { $0.hasPrefix("storage.error.") || $0.contains("Error.") }
        )
        let forbiddenEnglish = ["storage", "library location", "registered location"]
        let forbiddenChinese = ["存储", "库位置", "已登记的位置"]
        for key in errorKeys {
            let enValue = english[key]!.lowercased()
            let zhValue = chinese[key]!
            for term in forbiddenEnglish {
                precondition(!enValue.contains(term), "error/notice key \(key) mentions '\(term)'")
            }
            for term in forbiddenChinese {
                precondition(!zhValue.contains(term), "error/notice key \(key) mentions '\(term)'")
            }
        }
    }

    private static func startFailures() throws {
        func response(_ code: String, status: String = "error") throws -> WorkbenchStartFailure {
            let data = try JSONSerialization.data(withJSONObject: ["version": 1, "status": status, "code": code])
            return try JSONDecoder().decode(WorkbenchReadiness.self, from: data).failure
        }
        let failures = try [response("login-missing"), response("login-invalid"), response("unbound"),
                            response("workspace-occupied"),
                            response("create-path"), response("create-postgres"), response("create-failed"),
                            response("postgres"), response("storage-unavailable"), response("storage-project"),
                            response("unknown"), response("login-missing", status: "ready")]
        precondition(failures == [.loginMissing, .loginInvalid, .unbound, .workspaceOccupied, .createPath, .createPostgres,
                                  .createFailed, .postgres, .library, .project, .startup, .startup])
        precondition(!WorkbenchStartFailure.loginMissing.canRetry && WorkbenchStartFailure.postgres.canRetry)
    }

    private static func launchDestination() throws {
        let parent = URL(fileURLWithPath: "/Studies/量子图 Proofs", isDirectory: true)
        precondition(WorkbenchLaunch.restore(parent).arguments.suffix(1) == [parent.path])
        precondition(WorkbenchLaunch.select(parent).arguments.suffix(2) == ["--select", parent.path])
        precondition(WorkbenchLaunch.library.arguments.suffix(1) == ["--library"])
        let creation = WorkbenchLaunch.newManaged("量子图 Proofs")
        let arguments = creation.arguments.suffix(3)
        precondition(Array(arguments.prefix(2)) == ["--new-managed", "量子图 Proofs"])
        precondition(arguments.last.flatMap(UUID.init(uuidString:)) != nil)
        precondition(creation.arguments.suffix(3) == arguments)
        precondition(WorkbenchLaunch.newManaged("量子图 Proofs").arguments.last != arguments.last)
        func ready(_ path: String) throws -> WorkbenchReadiness {
            let data = try JSONSerialization.data(withJSONObject: ["version": 1, "status": "ready", "workspace": path])
            return try JSONDecoder().decode(WorkbenchReadiness.self, from: data)
        }
        let actual = try ready("/Studies/量子图 Proofs/Trellin")
        let invalid = try ready("Studies/量子图 Proofs/Trellin")
        precondition(actual.workspaceURL?.path == "/Studies/量子图 Proofs/Trellin")
        precondition(invalid.workspaceURL == nil)
    }

    private static func storageProtocol() throws {
        func reply(_ values: [String: Any]) throws -> StorageReply {
            let data = try JSONSerialization.data(withJSONObject: values)
            return try JSONDecoder().decode(StorageReply.self, from: data)
        }
        let valid: [String: Any] = [
            "version": 1,
            "status": "ready",
            "root": "/Studies/Trellin Library",
            "destination": "/Archive/Trellin Library",
            "confirmation": String(repeating: "a", count: 64),
            "project_count": 2,
            "files": 14,
            "bytes": Int64(8_512),
        ]
        let result = try reply(valid)
        let plan = result.plan!
        precondition(plan.projectCount == 2 && plan.files == 14 && plan.bytes == 8_512)
        precondition(plan.root.path == "/Studies/Trellin Library")
        precondition(StorageCommand.move(plan).arguments.suffix(3) ==
                     ["--storage-move", "/Archive/Trellin Library", String(repeating: "a", count: 64)])
        precondition(StorageCommand.preview(plan.destination).arguments.suffix(2) ==
                     ["--storage-preview", "/Archive/Trellin Library"])
        precondition(StorageCommand.information.arguments.suffix(1) == ["--storage-info"])
        for override: [String: Any] in [["version": 2], ["status": "error"], ["root": "Studies"],
                                         ["destination": "/Studies/Trellin Library"],
                                         ["confirmation": "stale"], ["project_count": -1], ["bytes": -1]] {
            let values = valid.merging(override) { _, later in later }
            let invalid = try reply(values)
            precondition(invalid.plan == nil)
        }
    }

    private static func projectSidebarProtocol() throws {
        let id = UUID(uuidString: "89ba7968-41d4-4b75-b00d-21e8ec00f7be")!
        let token = id.uuidString.lowercased()
        precondition(DesktopProjectsRequest(message: ["action": "list"]) == .list)
        precondition(DesktopProjectsRequest(message: ["action": "open", "id": token]) == .open(id))
        precondition(DesktopProjectsRequest(message: ["action": "new"]) == .newProject)
        precondition(DesktopProjectsRequest(message: ["action": "folder"]) == .folder)
        precondition(DesktopProjectsRequest(message: ["action": "storage"]) == .storage)
        precondition(DesktopProjectsRequest(message: ["action": "storage", "id": token]) == nil)
        precondition(DesktopProjectsRequest(message: ["action": "open", "id": "/Studies/Project"]) == nil)
        precondition(DesktopProjectsRequest(message: ["action": "open", "id": token, "path": "/Studies/Project"]) == nil)
        precondition(DesktopProjectsRequest(message: ["action": "new", "id": token]) == nil)
        precondition(DesktopProjectsRequest(message: ["action": "remove", "id": token]) == .remove(id))
        precondition(DesktopProjectsRequest(message: ["action": "remove"]) == nil)
        precondition(DesktopProjectsRequest(message: ["action": "rename", "id": token, "name": " Thesis "])
            == .rename(id, "Thesis"))
        precondition(DesktopProjectsRequest(message: ["action": "rename", "id": token, "name": "  "]) == nil)
        precondition(DesktopProjectsRequest(message: ["action": "rename", "id": token]) == nil)
        precondition(StorageCommand.rename(id, "Thesis").arguments.suffix(3) == ["--storage-rename", token, "Thesis"])
        precondition(StorageCommand.remove(id).arguments.suffix(2) == ["--storage-remove", token])
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("trellin-project-\(UUID())")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        let unavailable = folder.appendingPathComponent("unavailable")
        let entries = [folder, unavailable].map { ["id": token, "name": "量子图 Proofs", "path": $0.path] }
        let data = try JSONSerialization.data(withJSONObject: ["version": 1, "status": "ready", "projects": entries])
        let projects = try JSONDecoder().decode(StorageReply.self, from: data).projects!
        precondition(projects[0].sidebarEntry["available"] as? Bool == true)
        precondition(projects[1].sidebarEntry["available"] as? Bool == false)
        precondition(Set(projects[0].sidebarEntry.keys) == ["id", "name", "available"])
        let other = UUID()
        let flagged = [
            ["id": token, "name": "My research", "path": folder.path, "default": true, "hidden": true] as [String: Any],
            ["id": other.uuidString, "name": "Thesis", "path": folder.path, "default": false, "hidden": false],
        ]
        let flaggedData = try JSONSerialization.data(withJSONObject: ["version": 1, "status": "ready", "projects": flagged])
        let listed = try JSONDecoder().decode(StorageReply.self, from: flaggedData).projects!
        precondition(StorageProject.listed(listed, active: other).map(\.name) == ["Thesis"])
        precondition(StorageProject.listed(listed, active: id).map(\.name) == ["My research", "Thesis"])
        precondition(listed[0].sidebarEntry["default"] as? Bool == true && listed[1].sidebarEntry["default"] == nil)

        let resolved = try JSONSerialization.data(withJSONObject: ["version": 1, "status": "ready", "workspace": folder.path])
        let reply = try JSONDecoder().decode(StorageReply.self, from: resolved)
        let canonical = folder.standardizedFileURL.resolvingSymlinksInPath()
        precondition(reply.workspaceURL?.path == canonical.path)
        precondition(StorageCommand.resolve(id).arguments.suffix(2) == ["--storage-resolve", token])
        let launch = WorkbenchLaunch.registered(id, canonical)
        precondition(launch.arguments.suffix(2) == ["--registered-project", token])
        precondition(launch.isRestore && launch.location?.path == canonical.path)
        let matching = try JSONSerialization.data(withJSONObject: ["version": 1, "status": "ready", "project_id": token])
        let matchingReady = try JSONDecoder().decode(WorkbenchReadiness.self, from: matching)
        let missingReady = try JSONDecoder().decode(WorkbenchReadiness.self, from: resolved)
        precondition(matchingReady.matches(launch) && !missingReady.matches(launch))
        precondition(!matchingReady.matches(.registered(UUID(), canonical)))

        // #285: a remembered project that could not be reopened falls back to the library's default project.
        let fallback = try JSONSerialization.data(withJSONObject: [
            "version": 1, "status": "ready", "project_id": UUID().uuidString, "reopen_failed": "storage-project",
        ])
        let fallbackReady = try JSONDecoder().decode(WorkbenchReadiness.self, from: fallback)
        precondition(fallbackReady.reopenedLibrary && fallbackReady.matches(launch))
        let unidentified = try JSONSerialization.data(withJSONObject: [
            "version": 1, "status": "ready", "reopen_failed": "storage-project",
        ])
        let unidentifiedReady = try JSONDecoder().decode(WorkbenchReadiness.self, from: unidentified)
        precondition(!unidentifiedReady.reopenedLibrary && !unidentifiedReady.matches(launch))
        precondition(!matchingReady.reopenedLibrary)
    }

    private static func projectPositions() throws {
        let initial = URL(fileURLWithPath: "/Studies/Old")
        let moved = URL(fileURLWithPath: "/Archive/Moved")
        let other = URL(fileURLWithPath: "/Studies/Other")
        let firstId = UUID()
        let otherId = UUID()
        let claim = "11111111-1111-4111-8111-111111111111"
        let node = "goal:" + claim
        let prior = try JSONSerialization.data(withJSONObject: [
            "path": initial.path, "position": ["claimId": claim, "nodeId": node],
        ])
        let legacy = try JSONDecoder().decode(LastWorkspace.self, from: prior)
        precondition(legacy.projectId == nil)
        let restored = LastWorkspace.opened(moved, projectId: firstId, previous: legacy, restoredFrom: initial, positions: [:])
        precondition(restored.position?.nodeId == node)
        let positions = [firstId.uuidString.lowercased(): restored.position!]
        let switched = LastWorkspace.opened(other, projectId: otherId, previous: restored, restoredFrom: other, positions: positions)
        precondition(switched.position == nil)
        let returned = LastWorkspace.opened(moved, projectId: firstId, previous: switched, restoredFrom: moved, positions: positions)
        precondition(returned.position == restored.position)
        let replaced = LastWorkspace.opened(moved, projectId: otherId, previous: returned, restoredFrom: moved, positions: positions)
        precondition(replaced.position == nil)
    }

    /// #285: last project is restored from the library; legacy lastWorkspaceV1 is migrated once and then ignored.
    private static func legacyPreferencesMigration() throws {
        let suite = "org.researchmultiplier.trellin.test.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        precondition(WorkbenchLaunch.reopen.arguments.suffix(1) == ["--reopen"])
        precondition(WorkbenchLaunch.reopen.isRestore && WorkbenchLaunch.reopen.location == nil)
        guard case .reopen = LegacyPreferencesMigration.initialLaunch(from: defaults) else {
            preconditionFailure("Fresh defaults should launch with --reopen")
        }

        let projectId = UUID(uuidString: "89ba7968-41d4-4b75-b00d-21e8ec00f7be")!
        let claimId = UUID(uuidString: "11111111-1111-4111-8111-111111111111")!
        let nodeId = "goal:\(claimId.uuidString.lowercased())"
        let position = WorkbenchPosition(message: ["claimId": claimId.uuidString.lowercased(), "nodeId": nodeId])!
        precondition(StorageCommand.savePosition(projectId, position).arguments.suffix(4) == [
            "--storage-save-position", projectId.uuidString.lowercased(), claimId.uuidString.lowercased(), nodeId,
        ])
        let readyWithPosition = try JSONSerialization.data(withJSONObject: [
            "version": 1, "status": "ready", "project_id": projectId.uuidString.lowercased(),
            "position": ["claimId": claimId.uuidString.lowercased(), "nodeId": nodeId],
        ])
        let decodedReady = try JSONDecoder().decode(WorkbenchReadiness.self, from: readyWithPosition)
        precondition(decodedReady.position == position)

        let legacyLast = LastWorkspace(path: "/Studies/Legacy", projectId: projectId, position: position)
        defaults.set(try JSONEncoder().encode(legacyLast), forKey: LegacyPreferencesMigration.lastKey)
        defaults.set(try JSONEncoder().encode([projectId.uuidString.lowercased(): position]),
                     forKey: LegacyPreferencesMigration.positionsKey)

        let first = LegacyPreferencesMigration.initialLaunch(from: defaults)
        guard case let .reopenLegacy(payload) = first else {
            preconditionFailure("Unmigrated lastWorkspaceV1 should trigger one-time migration")
        }
        precondition(first.isRestore && first.arguments.suffix(2) == ["--reopen-legacy", payload])
        let decoded = try JSONSerialization.jsonObject(with: Data(payload.utf8)) as! [String: Any]
        precondition(decoded["projectId"] as? String == projectId.uuidString.lowercased())
        precondition(decoded["path"] as? String == "/Studies/Legacy")

        LegacyPreferencesMigration.complete(in: defaults)
        precondition(defaults.bool(forKey: LegacyPreferencesMigration.migratedKey))
        precondition(defaults.data(forKey: LegacyPreferencesMigration.lastKey) == nil)
        precondition(defaults.data(forKey: LegacyPreferencesMigration.positionsKey) == nil)

        // Even if lastWorkspaceV1 is written again later, migrated apps ignore it.
        defaults.set(try JSONEncoder().encode(legacyLast), forKey: LegacyPreferencesMigration.lastKey)
        guard case .reopen = LegacyPreferencesMigration.initialLaunch(from: defaults) else {
            preconditionFailure("Migrated app must ignore lastWorkspaceV1")
        }
    }

    private static func storageDestinationAliases() throws {
        let name = "trellin-native-storage-\(UUID())"
        let parent = URL(fileURLWithPath: "/private/tmp/\(name)", isDirectory: true)
        let alias = URL(fileURLWithPath: "/tmp/\(name)", isDirectory: true)
        let files = FileManager.default
        try files.createDirectory(at: parent, withIntermediateDirectories: false)
        defer { try? files.removeItem(at: parent) }
        let selected = alias.appendingPathComponent("Trellin Library", isDirectory: true)
        let reported = parent.appendingPathComponent("Trellin Library", isDirectory: true)
        let other = parent.appendingPathComponent("Different Library", isDirectory: true)
        precondition(!files.fileExists(atPath: reported.path))
        precondition(sameStorageDestination(selected, reported))
        precondition(!sameStorageDestination(selected, other))
        try files.createDirectory(at: reported, withIntermediateDirectories: false)
        precondition(sameStorageDestination(selected, reported))
    }

    private static func storageReplyBounds() throws {
        let bytes = Data("{\"version\":1}\n".utf8)
        for limit in [8, 100] {
            let response = Pipe()
            let reader = response.fileHandleForReading
            let writer = response.fileHandleForWriting
            try writer.write(contentsOf: bytes)
            try writer.close()
            defer { try? reader.close() }
            let result = StorageProcess.readReply(from: reader, limit: limit)
            if limit < bytes.count {
                precondition(result == nil)
            } else {
                precondition(result == bytes.dropLast())
            }
        }
    }

    private static func readLiveService() throws {
        let response = Pipe()
        let writer = response.fileHandleForWriting
        defer { try? writer.close() }
        let seen = DispatchSemaphore(value: 0)
        DispatchQueue.global().async {
            let ready = WorkbenchProcess.readiness(from: response.fileHandleForReading)
            precondition(ready?.code == "workspace")
            seen.signal()
        }
        try writer.write(contentsOf: Data("{\"version\":1,\"status\":\"error\",\"code\":\"workspace\"}\n".utf8))
        precondition(seen.wait(timeout: .now() + 2) == .success, "readiness blocked on a live service pipe")
    }

    private static func readiness() throws {
        let token = String(repeating: "a", count: 43)
        let valid = "http://127.0.0.1:51420/#session=\(token)"
        func response(_ address: String, version: Int = 1) throws -> WorkbenchReadiness {
            let data = try JSONSerialization.data(withJSONObject: ["version": version, "status": "ready", "url": address])
            return try JSONDecoder().decode(WorkbenchReadiness.self, from: data)
        }

        let accepted = try response(valid)
        precondition(accepted.sessionURL?.absoluteString == valid)
        let rejected = try [
            response(valid, version: 2),
            response(valid.replacingOccurrences(of: "127.0.0.1", with: "example.com")),
            response(valid.replacingOccurrences(of: ":51420", with: "")),
            response(valid.replacingOccurrences(of: "http:", with: "file:")),
            response(valid + "&extra=true"),
        ]
        precondition(rejected.allSatisfy { $0.sessionURL == nil })
    }

    private static func position() throws {
        let claimId = "11111111-1111-4111-8111-111111111111"
        let nodeId = "obligation:\(claimId):1"
        let selection = WorkbenchPosition(message: ["claimId": claimId, "nodeId": nodeId])!
        let saved = try JSONEncoder().encode(selection)
        let restored = try JSONDecoder().decode(WorkbenchPosition.self, from: saved)
        precondition(restored == selection)
        precondition(selection.script.contains(nodeId))
        precondition(WorkbenchPosition(message: ["claimId": claimId, "nodeId": "other study"]) == nil)
        precondition(WorkbenchPosition(message: ["claimId": "bad", "nodeId": nodeId]) == nil)
    }

    private static func releaseNotesLinks() {
        let path = "https://github.com/SAFuDarren/Trellin/releases/tag/"
        let allowed = ["v1.2.3", "1.2.3", "v0.0.0", "v999999999.1.2"]
        let rejectedTags = [
            "", "v1.2", "v1.2.3.4", "V1.2.3", "v01.2.3", "1.02.3", "1.2.03", "1..3",
            "v1000000000.1.2", "v1.2.3-rc.1", "v1.2.3+build", "１.2.3", "v%31.2.3",
            "v1.2.3#fragment", "v1.2.3?", "v1.2.3?scope=public", "v1.2.3/", "../tag/v1.2.3",
        ]
        let rejectedAddresses = [
            "http://github.com/SAFuDarren/Trellin/releases/tag/v1.2.3",
            "https://github.com:443/SAFuDarren/Trellin/releases/tag/v1.2.3",
            "https://example.test/SAFuDarren/Trellin/releases/tag/v1.2.3",
            "https://github.com@example.test/SAFuDarren/Trellin/releases/tag/v1.2.3",
            "https://github.com/SAFuDarren/another-project/releases/tag/v1.2.3",
            "https://github.com/SAFuDarren/Trellin/releases/latest",
            "https://github.com/SAFuDarren/Trellin/releases/download/v1.2.3/Trellin.zip",
        ]
        for tag in allowed {
            precondition(ReleaseNotesLink.isOfficial(URL(string: path + tag)!))
        }
        for address in rejectedTags.map({ path + $0 }) + rejectedAddresses {
            precondition(!ReleaseNotesLink.isOfficial(URL(string: address)!), "Accepted disallowed URL: " + address)
        }
    }

    private static func atlasBoxPreference() {
        precondition(AtlasBoxPreference.validated(["x": 18, "y": 14, "w": 186]) == ["x": 18, "y": 14, "w": 186])
        precondition(AtlasBoxPreference.validated(["x": 120.6, "y": 40.2, "w": 199.8]) == ["x": 121, "y": 40, "w": 200])
        precondition(AtlasBoxPreference.validated(["x": 18, "y": 14, "w": 109]) == nil)
        precondition(AtlasBoxPreference.validated(["x": 18, "y": 14, "w": 421]) == nil)
        precondition(AtlasBoxPreference.validated(["x": -1, "y": 14, "w": 186]) == nil)
        precondition(AtlasBoxPreference.validated(["x": 18, "y": 14, "w": true]) == nil)
        precondition(AtlasBoxPreference.validated(["x": 18, "y": 14]) == nil)
        precondition(AtlasBoxPreference.validated(["x": Double.nan, "y": 14, "w": 186]) == nil)
    }

    private static func workPinsPreference() {
        let valid = WorkPinsPreference.validated([
            ["kind": "claim", "id": "c-1", "label": "Main claim"],
            ["kind": "claim", "id": "c-1", "label": "Duplicate"],
            ["kind": "task", "id": "t-1"],
            ["kind": "other", "id": "x-1"],
            ["kind": "task", "id": "   "],
        ])
        precondition(valid?.count == 2)
        precondition(valid?[0] == ["kind": "claim", "id": "c-1", "label": "Main claim"])
        precondition(valid?[1] == ["kind": "task", "id": "t-1"])
        precondition(WorkPinsPreference.validated("bad") == nil)
        precondition(WorkPinsPreference.validated([])?.isEmpty == true)
    }

    private static func workbenchTabBridge() {
        let valid = WorkbenchTabBridge.validated([
            "scope": "project-1",
            "state": [
                "activeId": "tab-1",
                "tabs": [
                    ["id": "tab-1", "hash": "#workbench", "title": "Workbench", "pinned": false, "history": ["#workbench"], "historyIndex": 0, "scrollTop": 0],
                ],
            ],
        ])
        precondition(valid != nil)
        precondition(WorkbenchTabBridge.validated(["scope": "x", "state": ["activeId": "", "tabs": []]]) == nil)
        precondition(WorkbenchTabBridge.commandScript("new-tab")?.contains("new-tab") == true)
        precondition(WorkbenchTabBridge.commandScript("select-index", index: 9)?.contains(", 9)") == true)
        precondition(WorkbenchTabBridge.commandScript("select-index", index: 0) == nil)
        precondition(WorkbenchTabBridge.commandScript("eval('bad')") == nil)
    }

    private static func environment() {
        let environment = WorkbenchProcess.environment([
            "PATH": "/usr/bin:./bin:/custom", "RM_HUMAN_DSN": "unused",
            "RM_DATA_ROOT": "unused", "XDG_CONFIG_HOME": "/config",
            "RM_DESKTOP_TOOL_PATH": "/tool bin:./unsafe:/usr/bin:/tool bin",
        ], home: "/home")
        precondition(environment["RM_HUMAN_DSN"] == nil)
        precondition(environment["RM_DATA_ROOT"] == nil)
        precondition(environment["XDG_CONFIG_HOME"] == "/config")
        let binaries = environment["PATH"]!.split(separator: ":")
        precondition(binaries.first == "/tool bin")
        precondition(binaries.filter { $0 == "/tool bin" }.count == 1)
        precondition(binaries.filter { $0 == "/usr/bin" }.count == 1)
        precondition(!binaries.contains("./unsafe"))
        precondition(binaries.contains("/home/.local/bin"))
        precondition(binaries.contains("/home/.elan/bin"))
        precondition(binaries.contains("/opt/homebrew/opt/postgresql@18/bin"))
        precondition(binaries.contains("/custom"))
        precondition(!binaries.contains("./bin"))
    }
}
