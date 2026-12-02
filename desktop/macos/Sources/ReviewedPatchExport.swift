import Foundation

enum ReviewedPatchExport {
    // Keep the native handoff within the workbench's reviewed-patch limit.
    static let maxBytes = 256 * 1024

    struct Selection: Equatable {
        let origin: String
        let taskID: String
        let session: String

        init?(workbench: URL?, launch: URL?) {
            guard let workbench, let launch, launch.scheme == "http", launch.host == "127.0.0.1",
                  let port = launch.port, (1...65535).contains(port),
                  launch.user == nil, launch.password == nil, launch.path == "/", launch.query == nil,
                  let fragment = launch.fragment,
                  fragment.range(of: "^session=[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil,
                  workbench.scheme == launch.scheme, workbench.host == launch.host, workbench.port == port,
                  workbench.user == nil, workbench.password == nil, workbench.path == "/", workbench.query == nil,
                  let route = workbench.fragment, route.hasPrefix("agent-work/"),
                  let taskID = ReviewedPatchExport.canonicalID(String(route.dropFirst("agent-work/".count)))
            else { return nil }
            self.origin = "http://127.0.0.1:\(port)"
            self.taskID = taskID
            self.session = String(fragment.dropFirst("session=".count))
        }

        var arguments: [String: Any] {
            ["origin": origin, "task": taskID, "session": session, "limit": ReviewedPatchExport.maxBytes]
        }
    }

    enum SourceStatus: String {
        case ready, changed, unavailable, archived
    }

    struct Attachment {
        let runID: String
        let status: SourceStatus
        let bytes: Data

        init?(_ result: Any?) {
            guard let fields = result as? [String: String], fields.count == 3,
                  let runID = fields["run"], ReviewedPatchExport.canonicalID(runID) == runID,
                  let source = fields["source_status"], let status = SourceStatus(rawValue: source),
                  let encoded = fields["patch"], encoded.utf8.count <= 4 * ((maxBytes + 2) / 3),
                  let bytes = Data(base64Encoded: encoded), (1...maxBytes).contains(bytes.count)
            else { return nil }
            self.runID = runID
            self.status = status
            self.bytes = bytes
        }

        var filename: String { "reviewed-patch-\(runID).patch" }

        func save(to destination: URL) throws {
            guard destination.isFileURL, destination.pathExtension.lowercased() == "patch" else {
                throw CocoaError(.fileWriteInvalidFileName)
            }
            // Refuse an existing path even if another process creates it while the save panel is open.
            try bytes.write(to: destination, options: .withoutOverwriting)
        }
    }

    static let request = """
    if (window.location.origin !== origin || window.location.hash !== "#agent-work/" + task) return null;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    const options = {
        headers: {"X-RM-Session": session},
        cache: "no-store", credentials: "omit", redirect: "error",
        mode: "same-origin", referrerPolicy: "no-referrer", signal: controller.signal
    };
    try {
        const base = "/api/squad-runs/reviewed-patch";
        const detail = await fetch(base + "?task=" + encodeURIComponent(task), options);
        if (detail.status === 404) return "missing";
        if (!detail.ok) return null;
        const reviewed = await detail.json();
        const run = reviewed.run_id;
        if (typeof run !== "string" || !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(run)) return null;
        const attachment = await fetch(base + "/download?run=" + encodeURIComponent(run), options);
        const size = Number(attachment.headers.get("Content-Length"));
        if (!attachment.ok || attachment.headers.get("Content-Type") !== "application/octet-stream" ||
            !Number.isInteger(size) || size < 1 || size > limit) return null;
        const bytes = new Uint8Array(await attachment.arrayBuffer());
        if (bytes.length !== size) return null;
        let binary = "";
        for (let start = 0; start < bytes.length; start += 8192) {
            binary += String.fromCharCode(...bytes.subarray(start, start + 8192));
        }
        return {run, source_status: reviewed.source_status, patch: btoa(binary)};
    } finally {
        clearTimeout(timeout);
    }
    """

    private static func canonicalID(_ value: String) -> String? {
        guard let identifier = UUID(uuidString: value), identifier.uuidString.lowercased() == value else { return nil }
        return value
    }
}
