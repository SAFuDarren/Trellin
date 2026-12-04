import Combine
import Foundation

enum IntakeMode: String, Codable { case folder, paper }

struct IntakeIdentity: Codable, Equatable {
    let device: UInt64
    let inode: UInt64
    let birth_time_ns: UInt64?

    func encode(to encoder: Encoder) throws {
        var fields = encoder.container(keyedBy: CodingKeys.self)
        try fields.encode(device, forKey: .device)
        try fields.encode(inode, forKey: .inode)
        try fields.encode(birth_time_ns, forKey: .birth_time_ns)
    }
}

struct IntakeSelection: Decodable {
    let root: String
    let identity: IntakeIdentity
    let workspace: String?
}

struct IntakeReference: Codable {
    let path: String
    var sha256: String? = nil
}

struct IntakePreview: Decodable {
    struct Page: Decodable { let page: Int; let text: String }
    let path: String
    let status: String
    let sha256: String?
    let text: String?
    let pages: [Page]?
    let page_count: Int?
    let pages_included_through: Int?

    var pin: IntakeReference? {
        guard status == "available", let sha256, sha256.utf8.count == 64,
              sha256.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
              text?.isEmpty == false || pages?.isEmpty == false else { return nil }
        return IntakeReference(path: path, sha256: sha256)
    }
}

struct IntakeDraft: Codable {
    struct Source: Codable {
        let path: String
        let sha256: String
        let page_count: Int?
        let pages_included_through: Int?
    }
    struct Origin: Codable { let path: String; let sha256: String; let page: Int?; let quote: String }
    struct Item: Codable, Identifiable { let id: String; let kind: String; var label: String; let source: Origin }
    struct Link: Codable, Hashable { let from: String; let to: String; let kind: String }
    var title: String
    var question: String
    var items: [Item]
    var links: [Link]
    let sources: [Source]
}

struct IntakeReply: Decodable {
    let version: Int
    let status: String
    let code: String?
    let selection: IntakeSelection?
    let candidates: [IntakeReference]?
    let truncated: Bool?
    let files: [IntakePreview]?
    let models: [String]?
    let draft: IntakeDraft?
    let project: StorageProject?
}

struct IntakeCommand {
    enum Action: String { case inspect, candidates, preview, models, draft, confirm }
    let action: Action
    let body: Data?

    init(_ action: Action, body: Data? = nil) { self.action = action; self.body = body }

    init<T: Encodable>(_ action: Action, payload: T) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let data = try encoder.encode(payload)
        guard data.count <= (action == .confirm ? 256 : 64) * 1024 else { throw CocoaError(.fileWriteOutOfSpace) }
        self.init(action, body: data)
    }

    var arguments: [String] { WorkbenchLaunch.prefix + ["--intake-" + action.rawValue] }
    var timeout: TimeInterval {
        switch action {
        case .draft: return 120
        case .confirm: return 300
        default: return 30
        }
    }

    struct SourceRequest: Encodable {
        let root: String
        let identity: IntakeIdentity
        var references: [IntakeReference]? = nil
        var model: String? = nil
    }
    struct Confirmation: Encodable {
        let operation_id: String
        let mode: IntakeMode
        let root: String
        let identity: IntakeIdentity
        let draft: IntakeDraft
    }

    var allowsForcedStop: Bool { action != .confirm }

    typealias Runner = (Self, @escaping (IntakeReply?) -> Void) -> () -> Void

    static func runner(runtime: URL) -> Runner {
        { command, completion in
            let lifetime = LauncherCommandLifetime(allowsForcedStop: command.allowsForcedStop)
            DispatchQueue.global(qos: .userInitiated).async {
                let response = StorageProcess.exchange(runtime: runtime, arguments: command.arguments,
                                                       body: command.body, timeout: command.timeout, lifetime: lifetime)
                var reply: IntakeReply?
                if let (data, status) = response, let decoded = try? JSONDecoder().decode(IntakeReply.self, from: data),
                   decoded.version == 1, status == 0 ? decoded.status == "ready" : decoded.status == "error" {
                    reply = decoded
                }
                let answer = reply
                DispatchQueue.main.async { completion(answer) }
            }
            return { lifetime.cancel() }
        }
    }
}

final class ProjectIntakeSession: ObservableObject {
    enum Stage { case choose, existing, files, preview, review, blank, stale }
    @Published private(set) var stage: Stage = .choose
    @Published private(set) var mode: IntakeMode = .folder
    @Published private(set) var selection: IntakeSelection?
    @Published private(set) var paths: [String] = []
    @Published private(set) var checked: Set<String> = []
    @Published private(set) var files: [IntakePreview] = []
    @Published private(set) var models: [String] = []
    @Published var model = ""
    @Published private(set) var busy = false
    @Published private(set) var notice = ""
    @Published var title = ""
    @Published var question = ""
    @Published var items: [IntakeDraft.Item] = []
    @Published private(set) var links: [IntakeDraft.Link] = []
    @Published private(set) var keptItems: Set<String> = []
    @Published private(set) var keptLinks: Set<IntakeDraft.Link> = []
    @Published private(set) var frozen: IntakeCommand?
    @Published private(set) var existingProject: StorageProject?
    private var draftSources: [IntakeDraft.Source] = []
    private let run: IntakeCommand.Runner
    private let finish: (WorkbenchLaunch?) -> Void
    private var pending: UUID?
    private var cancelCall: (() -> Void)?
    private(set) var active = true

    init(run: @escaping IntakeCommand.Runner, finish: @escaping (WorkbenchLaunch?) -> Void) {
        self.run = run
        self.finish = finish
    }

    static func safePath(_ path: String) -> Bool {
        let parts = path.components(separatedBy: "/")
        return path.utf8.count <= 4096 && !path.contains("\\") &&
            !path.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) &&
            parts.allSatisfy { !$0.isEmpty && $0 != "." && $0 != ".." && $0.lowercased() != ".git" } &&
            ["pdf", "txt", "md", "markdown", "tex", "lean"].contains((path as NSString).pathExtension.lowercased())
    }

    static func relative(_ file: URL, to root: URL) -> String? {
        let base = root.pathComponents, picked = file.pathComponents
        guard file.isFileURL, root.isFileURL, picked.starts(with: base), picked.count > base.count else { return nil }
        let relative = picked.dropFirst(base.count).joined(separator: "/")
        return safePath(relative) ? relative : nil
    }

    private func call(_ command: IntakeCommand?, _ callback: @escaping (IntakeReply?) -> Void) {
        guard active, !busy, let command else { notice = "intake.invalid"; return }
        let token = UUID()
        pending = token
        busy = true
        notice = ""
        let cancel = run(command) { [weak self] reply in
            guard let self, self.active, self.pending == token else { return }
            self.pending = nil
            self.cancelCall = nil
            self.busy = false
            if reply?.status == "error" && reply?.code == "intake-changed" {
                self.stage = .stale
                self.notice = "intake.changed"
                return
            }
            callback(reply?.status == "ready" ? reply : nil)
        }
        if pending == token { cancelCall = cancel }
    }

    private func end(_ destination: WorkbenchLaunch?) {
        guard active else { return }
        active = false
        pending = nil
        cancelCall?()
        cancelCall = nil
        finish(destination)
    }

    func cancel() {
        if frozen == nil || !busy { end(nil) }
    }

    func restart() {
        guard active, !busy, stage == .stale else { return }
        selection = nil
        existingProject = nil
        frozen = nil
        paths = []; checked = []; files = []; models = []; model = ""
        title = ""; question = ""; items = []; links = []; keptItems = []; keptLinks = []; draftSources = []
        notice = ""
        stage = .choose
    }

    func blank() {
        guard active, !busy, frozen == nil else { return }
        title = ""
        stage = .blank
        notice = ""
    }

    func createBlank() {
        guard stage == .blank, validTitle else { return }
        end(.newManaged(title.trimmingCharacters(in: .whitespacesAndNewlines)))
    }

    var validTitle: Bool {
        let clean = title.trimmingCharacters(in: .whitespacesAndNewlines)
        return !clean.isEmpty && clean.unicodeScalars.count <= 120 &&
            !clean.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) })
    }

    func choose(_ choice: IntakeMode, url: URL) {
        guard active, stage == .choose, !busy, url.isFileURL else { return }
        mode = choice
        let paper = url.lastPathComponent
        guard choice == .folder || (Self.safePath(paper) && url.pathExtension.lowercased() == "pdf") else {
            notice = "intake.invalid"; return
        }
        let root = choice == .paper ? url.deletingLastPathComponent() : url
        call(try? IntakeCommand(.inspect, payload: ["root": root.path])) { [weak self] reply in
            guard let self else { return }
            guard let selected = reply?.selection, let canonical = localDirectoryURL(selected.root),
                  canonical.standardizedFileURL.path == root.standardizedFileURL.resolvingSymlinksInPath().path else {
                self.notice = "intake.unavailable"; return
            }
            self.selection = selected
            if let workspace = selected.workspace {
                if choice == .folder, let path = localDirectoryURL(workspace),
                   path.path == canonical.path || path.path == canonical.appendingPathComponent("Trellin").path {
                    self.end(.select(canonical))
                } else { self.stage = .files; self.notice = "intake.unavailable" }
                return
            }
            self.stage = .files
            if choice == .paper {
                self.paths = [paper]; self.checked = [paper]; self.preview()
            } else {
                self.call(self.request(.candidates)) { reply in
                    if let project = reply?.project, project.workspace != nil {
                        self.existingProject = project
                        self.stage = .existing
                        return
                    }
                    self.paths = (reply?.candidates ?? []).map(\.path).filter(Self.safePath)
                    self.checked = []
                    if reply?.truncated != false { self.notice = "intake.more" }
                }
            }
        }
    }

    private func request(_ action: IntakeCommand.Action, references: [IntakeReference]? = nil,
                         model: String? = nil) -> IntakeCommand? {
        guard let selection else { return nil }
        return try? IntakeCommand(action, payload: IntakeCommand.SourceRequest(
            root: selection.root, identity: selection.identity, references: references, model: model))
    }

    func add(_ urls: [URL]) {
        guard active, !busy, stage == .files, mode == .folder,
              let root = selection.flatMap({ localDirectoryURL($0.root) }) else { return }
        let added = urls.compactMap { Self.relative($0, to: root) }
        guard added.count == urls.count, checked.union(added).count <= 16 else { notice = "intake.selectionLimit"; return }
        for path in added where !paths.contains(path) { paths.append(path) }
        checked.formUnion(added)
        notice = ""
    }

    func check(_ path: String, keep: Bool) {
        guard active, !busy, stage == .files, paths.contains(path) else { return }
        if keep {
            guard checked.count < 16 else { notice = "intake.selectionLimit"; return }
            checked.insert(path)
        } else { checked.remove(path) }
        notice = ""
    }

    func preview() {
        guard stage == .files, !checked.isEmpty, checked.count <= 16 else { return }
        let names = paths.filter { checked.contains($0) }
        call(request(.preview, references: names.map { IntakeReference(path: $0) })) { [weak self] reply in
            guard let self else { return }
            guard let rows = reply?.files, rows.map(\.path) == names else { self.notice = "intake.unavailable"; return }
            self.files = rows
            self.stage = .preview
            guard rows.allSatisfy({ $0.pin != nil }) else { self.notice = "intake.materialUnavailable"; return }
            self.call(IntakeCommand(.models)) { reply in
                self.models = reply?.models ?? []
                self.model = self.models.first ?? ""
                if self.models.isEmpty { self.notice = "intake.noModel" }
            }
        }
    }

    func backToFiles() {
        guard active, !busy, stage == .preview, mode == .folder else { return }
        files = []; models = []; model = ""; notice = ""; stage = .files
    }

    func generate() {
        guard stage == .preview, !files.isEmpty, files.allSatisfy({ $0.pin != nil }), models.contains(model) else { return }
        call(request(.draft, references: files.compactMap(\.pin), model: model)) { [weak self] reply in
            guard let self else { return }
            guard let draft = reply?.draft, draft.sources.map(\.path) == self.files.map(\.path),
                  draft.sources.map(\.sha256) == self.files.compactMap({ $0.pin?.sha256 }),
                  Set(draft.items.map(\.id)).count == draft.items.count else { self.notice = "intake.draftFailed"; return }
            self.title = draft.title
            self.question = draft.question
            self.items = draft.items
            self.links = draft.links
            self.keptItems = Set(draft.items.map(\.id))
            self.keptLinks = Set(draft.links)
            self.draftSources = draft.sources
            self.stage = .review
        }
    }

    func keepItem(_ id: String, _ keep: Bool) {
        guard stage == .review, frozen == nil else { return }
        if keep { keptItems.insert(id) }
        else {
            keptItems.remove(id)
            keptLinks = keptLinks.filter { $0.from != id && $0.to != id }
        }
    }

    func keepLink(_ link: IntakeDraft.Link, _ keep: Bool) {
        guard stage == .review, frozen == nil, keptItems.contains(link.from), keptItems.contains(link.to) else { return }
        if keep { keptLinks.insert(link) } else { keptLinks.remove(link) }
    }

    func reopen() {
        guard stage == .existing, let project = existingProject, let url = project.workspace else { return }
        end(.registered(project.id, url))
    }

    func manual() {
        guard active, !busy, frozen == nil, let selection else { return }
        guard mode == .folder else { blank(); return }
        call(try? IntakeCommand(.inspect, payload: ["root": selection.root])) { [weak self] reply in
            guard let self else { return }
            guard let current = reply?.selection, current.root == selection.root, current.identity == selection.identity,
                  let root = localDirectoryURL(current.root) else { self.notice = "intake.unavailable"; return }
            self.end(.select(root))
        }
    }

    func confirm() {
        guard active, stage == .review, !busy, let selection else { return }
        if frozen == nil {
            let selected = items.filter { keptItems.contains($0.id) }
            let relations = links.filter { keptLinks.contains($0) && keptItems.contains($0.from) && keptItems.contains($0.to) }
            let edited = IntakeDraft(title: title.trimmingCharacters(in: .whitespacesAndNewlines),
                                     question: question, items: selected, links: relations, sources: draftSources)
            guard validTitle, !question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  question.unicodeScalars.count <= 4000, selected.allSatisfy({
                      !$0.label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0.label.unicodeScalars.count <= 2000
                  }) else { notice = "intake.invalid"; return }
            frozen = try? IntakeCommand(.confirm, payload: IntakeCommand.Confirmation(
                operation_id: UUID().uuidString.lowercased(), mode: mode, root: selection.root,
                identity: selection.identity, draft: edited))
        }
        call(frozen) { [weak self] reply in
            guard let self else { return }
            guard let project = reply?.project, let url = project.workspace else { self.notice = "intake.confirmFailed"; return }
            self.end(.registered(project.id, url))
        }
    }
}
