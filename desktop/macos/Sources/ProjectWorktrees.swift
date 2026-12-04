import AppKit
import SwiftUI

enum WorktreeAction: String {
    case create, inspect, remove
}

struct WorktreeEntry: Decodable, Identifiable {
    let id: UUID
    let label: String
    let state: String
}

struct WorktreeListing: Decodable {
    let revision: UUID?
    let folder: String
    let items: [WorktreeEntry]
}

struct WorktreeResult: Decodable {
    let id: UUID
    let state: String
    let directory: String?
}

@MainActor
final class ProjectWorktreesSession: ObservableObject {
    typealias Runner = (StorageCommand, @escaping (StorageReply?) -> Void) -> Void

    @Published private(set) var listing: WorktreeListing?
    @Published private(set) var busy = false
    @Published private(set) var errorKey: String?
    @Published private(set) var retryingCreate = false
    @Published var label = ""

    private let project: UUID
    private let run: Runner
    private let reveal: (URL) -> Void
    private var pending: (UUID, String)?

    init(project: UUID, run: @escaping Runner, reveal: @escaping (URL) -> Void) {
        self.project = project
        self.run = run
        self.reveal = reveal
    }

    func reload() {
        guard !busy else { return }
        busy = true
        errorKey = nil
        run(.worktrees(project)) { [weak self] reply in
            guard let self else { return }
            self.busy = false
            guard reply?.isReady == true, let listing = reply?.worktrees else {
                self.listing = nil
                self.errorKey = self.message(reply?.code)
                return
            }
            self.listing = listing
        }
    }

    func create() {
        let draft = label.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !busy, draft.unicodeScalars.count <= 80, listing?.revision != nil else { return }
        let (id, name) = pending ?? (UUID(), draft)
        pending = (id, name)
        perform(.create, id: id, name: name)
    }

    func act(_ action: WorktreeAction, on item: WorktreeEntry) {
        if item.state == "source-changed" { return }
        perform(action, id: item.id, name: action == .create ? item.label : nil)
    }

    private func perform(_ action: WorktreeAction, id: UUID, name: String?) {
        guard !busy, let revision = listing?.revision else { return }
        busy = true
        errorKey = nil
        run(.worktree(project, action, id, revision, name)) { [weak self] reply in
            guard let self else { return }
            self.busy = false
            if action == .create, self.pending?.0 == id {
                self.retryingCreate = reply == nil || reply?.code == "worktree-git-failed"
                if !self.retryingCreate { self.pending = nil }
            }
            guard reply?.isReady == true, let result = reply?.worktree, result.id == id else {
                self.errorKey = self.message(reply?.code)
                return
            }
            switch action {
            case .inspect:
                if let url = localDirectoryURL(result.directory) { self.reveal(url) }
                else { self.errorKey = "worktrees.error.recovery" }
            case .create, .remove:
                if action == .create { self.label = "" }
                self.reload()
            }
        }
    }

    private func message(_ code: String?) -> String {
        switch code {
        case "storage-project": return "worktrees.error.unlinked"
        case "storage-busy": return "worktrees.error.busy"
        case "worktree-repository": return "worktrees.error.repository"
        case "worktree-source-changed", "storage-stale": return "worktrees.error.source"
        case "worktree-has-changes": return "worktrees.error.changes"
        case "worktree-git-unavailable": return "worktrees.error.git"
        case "worktree-git-config": return "worktrees.error.config"
        case "worktree-limit", "worktree-unsupported-tree": return "worktrees.error.contents"
        case "worktree-needs-recovery", "worktree-unsafe-path", "worktree-removed":
            return "worktrees.error.recovery"
        default: return "worktrees.error.general"
        }
    }
}

struct ProjectWorktreesView: View {
    @ObservedObject var session: ProjectWorktreesSession
    let close: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                Text(localized("worktrees.title")).font(.title2.bold())
                if let listing = session.listing {
                    Text(listing.folder).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            if let listing = session.listing {
                body(for: listing)
            }
            if let error = session.errorKey {
                Text(localized(error)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                if session.busy { ProgressView().controlSize(.small) }
                if session.errorKey != nil {
                    Button(localized("worktrees.reload")) { session.reload() }
                        .disabled(session.busy)
                }
                Spacer()
                Button(localized("worktrees.done"), action: close).keyboardShortcut(.cancelAction)
                    .disabled(session.busy)
            }
        }
        .padding(24)
        .frame(width: 540, alignment: .leading)
        .onAppear { if session.listing == nil && session.errorKey == nil { session.reload() } }
    }

    private func body(for listing: WorktreeListing) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if listing.items.isEmpty {
                Text(localized("worktrees.empty")).foregroundStyle(.secondary)
            } else {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(listing.items) { item in
                            HStack {
                                Text(item.label.isEmpty ? localized("worktrees.unnamed") : item.label)
                                    .lineLimit(1).frame(maxWidth: .infinity, alignment: .leading)
                                actions(for: item)
                            }
                            .padding(.vertical, 7)
                            Divider()
                        }
                    }
                }.frame(height: min(CGFloat(listing.items.count) * 40, 200))
            }
            HStack {
                TextField(localized("worktrees.name"), text: $session.label)
                    .onSubmit { session.create() }
                    .disabled(session.retryingCreate)
                Button {
                    session.create()
                } label: {
                    Text(localized(session.retryingCreate ? "worktrees.retry" : "worktrees.create")).fontWeight(.semibold)
                }
                .buttonStyle(.bordered)
                .disabled(session.label.unicodeScalars.count > 80)
            }
        }
        .disabled(session.busy || listing.revision == nil)
    }

    @ViewBuilder
    private func actions(for item: WorktreeEntry) -> some View {
        switch item.state {
        case "ready":
            Button(localized("worktrees.open")) { session.act(.inspect, on: item) }
            Button(localized("worktrees.remove")) { session.act(.remove, on: item) }
        case "creating":
            Button(localized("worktrees.resume")) { session.act(.create, on: item) }
        case "removing":
            Button(localized("worktrees.remove")) { session.act(.remove, on: item) }
        default:
            Text(localized("worktrees.relinked")).font(.caption).foregroundStyle(.secondary)
        }
    }
}
