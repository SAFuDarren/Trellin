import Foundation

struct WorkbenchTabBridge {
    static let maxTabs = 24
    static let maxPayloadBytes = 65_536

    static func validated(_ value: Any?) -> String? {
        guard let envelope = value as? [String: Any],
              let state = envelope["state"] as? [String: Any],
              let tabs = state["tabs"] as? [[String: Any]],
              !tabs.isEmpty, tabs.count <= maxTabs,
              let activeId = state["activeId"] as? String, !activeId.isEmpty,
              JSONSerialization.isValidJSONObject(state),
              let data = try? JSONSerialization.data(withJSONObject: state),
              data.count <= maxPayloadBytes,
              let json = String(data: data, encoding: .utf8) else { return nil }
        return json
    }

    static func commandScript(_ command: String, index: Int? = nil) -> String? {
        let allowed = ["new-tab", "close-tab", "back", "forward", "select-index"]
        guard allowed.contains(command) else { return nil }
        if command == "select-index" {
            guard let index, (1...9).contains(index) else { return nil }
            return "Boolean(window.__trellinTabCommand && window.__trellinTabCommand('select-index', \(index)))"
        }
        return "Boolean(window.__trellinTabCommand && window.__trellinTabCommand('\(command)'))"
    }
}

struct WorkPinsPreference: Codable, Equatable {
    static let maxPins = 50

    static func validated(_ value: Any?) -> [[String: String]]? {
        guard let list = value as? [[String: Any]] else { return nil }
        var seen = Set<String>()
        var result: [[String: String]] = []
        for entry in list {
            guard let kind = entry["kind"] as? String, kind == "claim" || kind == "task",
                  let rawId = entry["id"] as? String else { continue }
            let id = rawId.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !id.isEmpty, id.utf8.count <= 128 else { continue }
            let key = "\(kind):\(id)"
            guard !seen.contains(key) else { continue }
            seen.insert(key)
            var record = ["kind": kind, "id": id]
            if let rawLabel = entry["label"] as? String {
                let label = String(rawLabel.trimmingCharacters(in: .whitespacesAndNewlines).prefix(200))
                if !label.isEmpty { record["label"] = label }
            }
            result.append(record)
            if result.count >= maxPins { break }
        }
        return result
    }
}

struct AtlasBoxPreference: Codable, Equatable {
    let x: Int
    let y: Int
    let w: Int

    static func validated(_ value: Any?) -> [String: Int]? {
        guard let fields = value as? [String: NSNumber], fields.count == 3 else { return nil }
        func finiteInt(_ key: String, in range: ClosedRange<Int>) -> Int? {
            guard let number = fields[key], CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
            let raw = number.doubleValue
            guard raw.isFinite else { return nil }
            let rounded = Int(raw.rounded())
            return range.contains(rounded) ? rounded : nil
        }
        guard let x = finiteInt("x", in: 0...8192),
              let y = finiteInt("y", in: 0...8192),
              let w = finiteInt("w", in: 110...420) else { return nil }
        return ["x": x, "y": y, "w": w]
    }
}

struct WorkbenchPosition: Codable, Equatable {
    let claimId: UUID
    let nodeId: String

    init?(message: Any) {
        guard let fields = message as? [String: String], fields.count == 2,
              let claimId = fields["claimId"].flatMap(UUID.init(uuidString:)),
              let nodeId = fields["nodeId"], nodeId.utf8.count <= 100,
              nodeId.range(of: "^[a-z-]+:[0-9a-f:-]+$", options: .regularExpression) != nil
        else { return nil }
        self.claimId = claimId
        self.nodeId = nodeId
    }

    var script: String {
        let position = ["claimId": claimId.uuidString.lowercased(), "nodeId": nodeId]
        guard let data = try? JSONEncoder().encode(position) else { return "" }
        return "window.trellinPosition = \(String(decoding: data, as: UTF8.self));"
    }
}

struct LastWorkspace: Codable {
    let path: String
    let projectId: UUID?
    var position: WorkbenchPosition?

    static func opened(_ workspace: URL, projectId: UUID?, previous: LastWorkspace?,
                       restoredFrom: URL?, positions: [String: WorkbenchPosition]) -> LastWorkspace {
        let matchesProject = projectId != nil && previous?.projectId == projectId
        let matchesLegacy = previous?.projectId == nil &&
            (previous?.path == workspace.path || (restoredFrom != nil && previous?.path == restoredFrom?.path))
        let remembered = projectId.flatMap { positions[$0.uuidString.lowercased()] }
        let position = remembered ?? (matchesProject || matchesLegacy ? previous?.position : nil)
        return LastWorkspace(path: workspace.path, projectId: projectId, position: position)
    }
}

struct LegacyPreferencesMigration {
    static let migratedKey = "migratedLibraryPreferencesV1"
    static let lastKey = "lastWorkspaceV1"
    static let positionsKey = "workspacePositionsV1"

    /// Read legacy macOS preferences once, if not yet migrated, and return the launch to run (#285).
    static func initialLaunch(from defaults: UserDefaults) -> WorkbenchLaunch {
        guard !defaults.bool(forKey: migratedKey) else { return .reopen }
        let legacyLast = defaults.data(forKey: lastKey).flatMap {
            try? JSONDecoder().decode(LastWorkspace.self, from: $0)
        }
        let legacyPositions = defaults.data(forKey: positionsKey).flatMap {
            try? JSONDecoder().decode([String: WorkbenchPosition].self, from: $0)
        }
        guard legacyLast != nil || (legacyPositions?.isEmpty == false) else { return .reopen }
        var payload: [String: Any] = [:]
        if let legacyLast {
            if let path = localDirectoryURL(legacyLast.path)?.path { payload["path"] = path }
            if let id = legacyLast.projectId { payload["projectId"] = id.uuidString.lowercased() }
            if let pos = legacyLast.position {
                payload["position"] = ["claimId": pos.claimId.uuidString.lowercased(), "nodeId": pos.nodeId]
            }
        }
        if let legacyPositions, !legacyPositions.isEmpty {
            var encoded: [String: [String: String]] = [:]
            for (key, pos) in legacyPositions {
                encoded[key.lowercased()] = ["claimId": pos.claimId.uuidString.lowercased(), "nodeId": pos.nodeId]
            }
            payload["positions"] = encoded
        }
        guard !payload.isEmpty,
              let data = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]),
              let json = String(data: data, encoding: .utf8) else { return .reopen }
        return .reopenLegacy(json)
    }

    /// Mark legacy preferences migrated and remove old keys so subsequent launches ignore lastWorkspaceV1.
    static func complete(in defaults: UserDefaults) {
        defaults.set(true, forKey: migratedKey)
        defaults.removeObject(forKey: lastKey)
        defaults.removeObject(forKey: positionsKey)
    }
}

struct WorkbenchReadiness: Decodable {
    let version: Int
    let status: String
    let url: URL?
    let warnings: [String]?
    let code: String?
    let workspace: String?
    let name: String?
    let project_id: UUID?
    let position: WorkbenchPosition?
    /// The remembered project could not be reopened, so the library opened instead (#285).
    let reopen_failed: String?

    var workspaceURL: URL? {
        localDirectoryURL(workspace)
    }

    func matches(_ launch: WorkbenchLaunch) -> Bool {
        if case let .registered(id, _, false) = launch { return project_id == id }
        return launch.projectId == nil || project_id == launch.projectId || (launch.isRestore && reopenedLibrary)
    }

    var reopenedLibrary: Bool { reopen_failed != nil && project_id != nil }

    var failure: WorkbenchStartFailure {
        guard version == 1, status == "error", let code else { return .startup }
        if code == "storage-project" { return .project }
        if code.hasPrefix("storage-") { return .library }
        return WorkbenchStartFailure(rawValue: code) ?? .startup
    }

    var sessionURL: URL? {
        guard version == 1, status == "ready", let url, url.scheme == "http",
              url.host == "127.0.0.1", let port = url.port, (1...65535).contains(port),
              url.user == nil, url.password == nil, url.path == "/", url.query == nil,
              let fragment = url.fragment,
              fragment.range(of: "^session=[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil
        else { return nil }
        return url
    }
}

enum WorkbenchStartFailure: String, CaseIterable {
    case workspace, unbound, postgres, schema, install, startup
    case loginMissing = "login-missing"
    case loginInvalid = "login-invalid"
    case workspaceOccupied = "workspace-occupied"
    case createPath = "create-path"
    case createPostgres = "create-postgres"
    case createFailed = "create-failed"
    case library, project

    var canRetry: Bool { self == .postgres || self == .createPostgres || self == .startup || self == .library }
}

func localDirectoryURL(_ path: String?) -> URL? {
    guard let path, path.hasPrefix("/"), !path.contains("\0") else { return nil }
    return URL(fileURLWithPath: path, isDirectory: true).standardizedFileURL.resolvingSymlinksInPath()
}

enum WorkbenchLaunch {
    case restore(URL)
    case registered(UUID, URL, allowFallback: Bool = true)
    case reopen
    case reopenLegacy(String)
    case select(URL)
    case library
    case newManaged(String, operation: UUID = UUID())

    static let prefix = ["-I", "-B", "-m", "research_multiplier.workbench.desktop"]

    var arguments: [String] {
        switch self {
        case let .restore(workspace): return Self.prefix + [workspace.path]
        case let .registered(id, _, allowFallback):
            return Self.prefix + [allowFallback ? "--registered-project" : "--open-registered-project",
                                  id.uuidString.lowercased()]
        case .reopen: return Self.prefix + ["--reopen"]
        case let .reopenLegacy(payload): return Self.prefix + ["--reopen-legacy", payload]
        case let .select(folder): return Self.prefix + ["--select", folder.path]
        case .library: return Self.prefix + ["--library"]
        case let .newManaged(name, operation): return Self.prefix + ["--new-managed", name, operation.uuidString.lowercased()]
        }
    }

    var location: URL? {
        switch self {
        case let .restore(url), let .registered(_, url, _), let .select(url):
            return url.standardizedFileURL.resolvingSymlinksInPath()
        case .reopen, .reopenLegacy, .library, .newManaged:
            return nil
        }
    }

    var isRestore: Bool {
        switch self {
        case .restore, .registered, .reopen, .reopenLegacy: return true
        case .select, .library, .newManaged: return false
        }
    }

    var projectId: UUID? {
        if case let .registered(id, _, _) = self { return id }
        return nil
    }
}

/// Proof edits travel only between WebKit views for the same registered project.
struct ProjectSwitchEdits {
    private struct Edit: Codable {
        let claimId: String
        let nodeId: String
        let text: String
        let baseRevision: String?
    }

    private let json: String
    let isEmpty: Bool

    init?(_ raw: Any?) {
        guard let json = raw as? String,
              let edits = try? JSONDecoder().decode([Edit].self, from: Data(json.utf8)),
              edits.allSatisfy({
                  WorkbenchPosition(message: ["claimId": $0.claimId, "nodeId": $0.nodeId]) != nil &&
                  $0.text.utf16.count <= 1500 &&
                  ($0.baseRevision.map { UUID(uuidString: $0) != nil } ?? true)
              }),
              let canonical = try? JSONEncoder().encode(edits)
        else { return nil }
        self.json = String(decoding: canonical, as: UTF8.self)
        isEmpty = edits.isEmpty
    }

    var script: String { "window.trellinProofEdits = \(json);" }
}

struct ProjectSwitchRecovery {
    let original: WorkbenchLaunch
    let destination: WorkbenchLaunch
    let edits: ProjectSwitchEdits
    private(set) var returning = false

    mutating func failed() -> WorkbenchLaunch? {
        guard !returning else { return nil }
        returning = true
        return original
    }

    func restores(_ result: WorkbenchReadiness) -> Bool {
        returning && result.workspaceURL == original.location &&
            (original.projectId == nil || result.project_id == original.projectId)
    }
}

/// One child owns one project's loopback service and its in-memory session.
final class WorkbenchProcess {
    private let process = Process()
    private let lifetime = Pipe()
    private let response = Pipe()

    func start(runtime: URL, launch: WorkbenchLaunch, onReady: @escaping (WorkbenchReadiness?) -> Void,
               onExit: @escaping () -> Void) throws {
        process.executableURL = runtime
        process.arguments = launch.arguments
        process.environment = Self.environment(ProcessInfo.processInfo.environment, home: NSHomeDirectory())
        process.standardInput = lifetime
        process.standardOutput = response
        process.standardError = FileHandle.nullDevice
        process.terminationHandler = { _ in DispatchQueue.main.async(execute: onExit) }
        try process.run()
        let reader = response.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async {
            let readiness = Self.readiness(from: reader)
            try? reader.close()
            DispatchQueue.main.async { onReady(readiness) }
        }
    }

    func stop() {
        // EOF stops accepting connections and lets the server drain current requests.
        try? lifetime.fileHandleForWriting.close()
    }

    func waitForExit(_ completion: @escaping () -> Void) {
        DispatchQueue.global(qos: .userInitiated).async { [process] in
            process.waitUntilExit()
            DispatchQueue.main.async(execute: completion)
        }
    }

    func cancelStartup() {
        stop()
        if process.isRunning { process.terminate() }
    }

    static func environment(_ base: [String: String], home: String) -> [String: String] {
        var environment = base.filter { key, _ in
            !(key.hasPrefix("RM_") && key.hasSuffix("_DSN")) && key != "RM_DATA_ROOT"
        }
        // LaunchServices does not preserve shell PATH overrides. Keep a separate setting for custom tool directories.
        let configured = (base["RM_DESKTOP_TOOL_PATH"] ?? "").components(separatedBy: ":")
        let defaults = ["\(home)/.elan/bin", "\(home)/.local/bin", "/opt/homebrew/opt/postgresql@18/bin",
                        "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
        let inherited = (base["PATH"] ?? "").components(separatedBy: ":")
        var seen = Set<String>()
        environment["PATH"] = (configured + defaults + inherited)
            .filter { $0.hasPrefix("/") && seen.insert($0).inserted }.joined(separator: ":")
        return environment
    }

    static func readiness(from file: FileHandle) -> WorkbenchReadiness? {
        var bytes = Data()
        // The child stays alive after sending the line. Read the currently
        // available pipe data instead of waiting to fill a fixed-size buffer.
        while bytes.count <= 4096 {
            let chunk = file.availableData
            if chunk.isEmpty { break }
            if let newline = chunk.firstIndex(of: 10) {
                bytes.append(chunk.prefix(upTo: newline))
                return bytes.count <= 4096 ? (try? JSONDecoder().decode(WorkbenchReadiness.self, from: bytes)) : nil
            }
            bytes.append(chunk)
        }
        return nil
    }
}
