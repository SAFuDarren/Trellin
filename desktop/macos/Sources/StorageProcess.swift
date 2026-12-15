import Foundation

func sameStorageDestination(_ first: URL, _ second: URL) -> Bool {
    func normalizedPath(_ url: URL) -> String? {
        let leaf = url.lastPathComponent
        guard url.isFileURL, !leaf.isEmpty, leaf != ".", leaf != "..", !leaf.contains("/"),
              let parent = realpath(url.deletingLastPathComponent().path, nil) else { return nil }
        defer { free(parent) }
        // Resolve the existing parent so aliases compare even before the move creates the leaf.
        return URL(fileURLWithPath: String(cString: parent), isDirectory: true)
            .appendingPathComponent(leaf, isDirectory: true).path
    }
    guard let path = normalizedPath(first) else { return false }
    return path == normalizedPath(second)
}

enum StorageCommand {
    case information
    case worktrees(UUID)
    case worktree(UUID, WorktreeAction, UUID, UUID, String?)
    case resolve(UUID)
    case preview(URL)
    case move(StoragePlan)
    case upgrade(URL)
    case rename(UUID, String)
    case remove(UUID)
    case savePosition(UUID, WorkbenchPosition)

    var timeout: TimeInterval {
        switch self {
        case .information, .resolve, .rename, .remove, .savePosition: return 15
        case .worktrees: return 15
        case .worktree: return 120
        case .preview: return 300
        case .move, .upgrade: return 1_800
        }
    }

    var arguments: [String] {
        let options: [String]
        switch self {
        case .information: options = ["--storage-info"]
        case let .worktrees(project): options = ["--storage-worktrees", project.uuidString.lowercased()]
        case let .worktree(project, _, _, _, _): options = ["--storage-worktree", project.uuidString.lowercased()]
        case let .resolve(id): options = ["--storage-resolve", id.uuidString.lowercased()]
        case let .preview(destination): options = ["--storage-preview", destination.path]
        case let .move(plan): options = ["--storage-move", plan.destination.path, plan.confirmation]
        case let .upgrade(workspace): options = ["--upgrade-project", workspace.path]
        case let .rename(id, name): options = ["--storage-rename", id.uuidString.lowercased(), name]
        case let .remove(id): options = ["--storage-remove", id.uuidString.lowercased()]
        case let .savePosition(id, position):
            options = ["--storage-save-position", id.uuidString.lowercased(),
                       position.claimId.uuidString.lowercased(), position.nodeId]
        }
        return WorkbenchLaunch.prefix + options
    }

    var body: Data? {
        guard case let .worktree(_, action, id, revision, label) = self else { return nil }
        var payload = [
            "action": action.rawValue,
            "worktree_id": id.uuidString.lowercased(),
            "expected_revision": revision.uuidString.lowercased(),
        ]
        if let label { payload["label"] = label }
        return try? JSONEncoder().encode(payload)
    }
}

enum DesktopProjectsRequest: Equatable {
    case list
    case open(UUID)
    case newProject
    case folder
    /// Settings → Advanced → Library location (#289).
    case storage
    /// #302: manage projects from the switcher. Removing keeps the folder and database.
    case rename(UUID, String)
    case remove(UUID)

    init?(message: Any) {
        guard let fields = message as? [String: String] else { return nil }
        switch fields["action"] {
        case "list" where fields.count == 1: self = .list
        case "new" where fields.count == 1: self = .newProject
        case "folder" where fields.count == 1: self = .folder
        case "storage" where fields.count == 1: self = .storage
        case "open" where fields.count == 2:
            guard let value = fields["id"], let id = UUID(uuidString: value) else { return nil }
            self = .open(id)
        case "remove" where fields.count == 2:
            guard let value = fields["id"], let id = UUID(uuidString: value) else { return nil }
            self = .remove(id)
        case "rename" where fields.count == 3:
            guard let value = fields["id"], let id = UUID(uuidString: value),
                  let name = fields["name"]?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !name.isEmpty, name.count <= 120 else { return nil }
            self = .rename(id, name)
        default: return nil
        }
    }
}

struct StorageProject: Decodable {
    let id: UUID
    let name: String
    let path: String
    /// The project Trellin created for the researcher, and whether it is empty and left out of the switcher (#302).
    let isDefault: Bool?
    let hidden: Bool?

    enum CodingKeys: String, CodingKey {
        case id, name, path, hidden
        case isDefault = "default"
    }

    var workspace: URL? { localDirectoryURL(path) }

    var availableWorkspace: URL? {
        guard let workspace else { return nil }
        var directory: ObjCBool = false
        return FileManager.default.fileExists(atPath: workspace.path, isDirectory: &directory) && directory.boolValue
            ? workspace : nil
    }

    var sidebarEntry: [String: Any] {
        var entry: [String: Any] = ["id": id.uuidString.lowercased(), "name": name, "available": availableWorkspace != nil]
        if isDefault == true { entry["default"] = true }
        return entry
    }

    static func recoveryChoices(_ projects: [StorageProject], excluding failed: URL?) -> [StorageProject] {
        projects.filter { project in
            guard let available = project.availableWorkspace else { return false }
            return available != failed
        }
    }

    /// The switcher lists every project except an empty default, which stays only while it is open.
    static func listed(_ projects: [StorageProject], active: UUID?) -> [StorageProject] {
        projects.filter { $0.hidden != true || $0.id == active }
    }
}

struct StoragePlan {
    let root: URL
    let destination: URL
    let confirmation: String
    let projectCount: Int
    let files: Int
    let bytes: Int64
}

struct StorageReply: Decodable {
    let version: Int
    let status: String
    let code: String?
    let root: String?
    let destination: String?
    let confirmation: String?
    let project_count: Int?
    let files: Int?
    let bytes: Int64?
    let backup: String?
    let workspace: String?
    let projects: [StorageProject]?
    let worktrees: WorktreeListing?
    let worktree: WorktreeResult?

    var isReady: Bool { version == 1 && status == "ready" }
    var rootURL: URL? { isReady ? localDirectoryURL(root) : nil }
    var backupURL: URL? { isReady ? localDirectoryURL(backup) : nil }
    var workspaceURL: URL? { isReady ? localDirectoryURL(workspace) : nil }

    var plan: StoragePlan? {
        guard let root = rootURL, let destination = localDirectoryURL(destination), root != destination,
              let confirmation, confirmation.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil,
              let projectCount = project_count, projectCount >= 0,
              let files, files >= 0, let bytes, bytes >= 0 else { return nil }
        return StoragePlan(root: root, destination: destination, confirmation: confirmation,
                           projectCount: projectCount, files: files, bytes: bytes)
    }
}

final class LauncherCommandLifetime {
    private let lock = NSLock()
    private var child: Process?
    private var cancelled = false
    let allowsForcedStop: Bool

    init(allowsForcedStop: Bool = false) { self.allowsForcedStop = allowsForcedStop }

    func start(_ process: Process) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard !cancelled else { return false }
        do { try process.run() } catch { return false }
        child = process
        return true
    }

    func cancel() {
        lock.lock()
        defer { lock.unlock() }
        cancelled = true
        guard let process = child, process.isRunning else { return }
        process.terminate()
        guard allowsForcedStop else { return }
        DispatchQueue.global().asyncAfter(deadline: .now() + 2) {
            self.lock.lock()
            defer { self.lock.unlock() }
            if self.child === process && process.isRunning { kill(process.processIdentifier, SIGKILL) }
        }
    }

    func finished() {
        lock.lock()
        child = nil
        lock.unlock()
    }
}

enum StorageProcess {
    static func run(_ command: StorageCommand, runtime: URL, completion: @escaping (StorageReply?) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let reply = execute(command, runtime: runtime)
            DispatchQueue.main.async { completion(reply) }
        }
    }

    private static func execute(_ command: StorageCommand, runtime: URL) -> StorageReply? {
        guard let (data, status) = exchange(runtime: runtime, arguments: command.arguments, body: command.body,
                                            timeout: command.timeout, lifetime: LauncherCommandLifetime()),
              let reply = try? JSONDecoder().decode(StorageReply.self, from: data),
              reply.version == 1 else { return nil }
        if status == 0 { return reply.isReady ? reply : nil }
        return reply.status == "error" ? reply : nil
    }

    static func exchange(runtime: URL, arguments: [String], body: Data?, timeout: TimeInterval,
                         lifetime: LauncherCommandLifetime) -> (Data, Int32)? {
        let process = Process()
        let response = Pipe()
        let request = body == nil ? nil : Pipe()
        process.executableURL = runtime
        process.arguments = arguments
        process.environment = WorkbenchProcess.environment(ProcessInfo.processInfo.environment, home: NSHomeDirectory())
        process.standardInput = request?.fileHandleForReading ?? FileHandle.nullDevice
        process.standardOutput = response
        process.standardError = FileHandle.nullDevice
        if let writer = request?.fileHandleForWriting,
           fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1) == -1 { return nil }
        guard lifetime.start(process) else { return nil }
        try? request?.fileHandleForReading.close()
        try? response.fileHandleForWriting.close()
        let deadline = DispatchWorkItem { lifetime.cancel() }
        DispatchQueue.global().asyncAfter(deadline: .now() + timeout, execute: deadline)
        defer { deadline.cancel(); lifetime.finished() }

        if let request, let body {
            // Drain stdout concurrently even if an older launcher rejects this command before reading stdin.
            DispatchQueue.global().async {
                defer { try? request.fileHandleForWriting.close() }
                try? request.fileHandleForWriting.write(contentsOf: body)
            }
        }
        let data = readReply(from: response.fileHandleForReading)
        try? response.fileHandleForReading.close()
        process.waitUntilExit()
        return data.map { ($0, process.terminationStatus) }
    }

    static func readReply(from reader: FileHandle, limit: Int = 2 * 1024 * 1024) -> Data? {
        var result = Data()
        while result.count <= limit {
            guard let chunk = try? reader.read(upToCount: 65_536), !chunk.isEmpty else { return nil }
            if let newline = chunk.firstIndex(of: 10) {
                result.append(chunk.prefix(upTo: newline))
                return result.count <= limit ? result : nil
            }
            result.append(chunk)
        }
        return nil
    }
}
