import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ProjectIntakeView: View {
    @ObservedObject var session: ProjectIntakeSession
    let pick: (IntakeMode) -> Void
    let addFiles: () -> Void

    private func label(_ key: String) -> String { localized("intake." + key) }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(localized("projects.new.title")).font(.title2.bold())
            if let selection = session.selection, session.stage != .blank {
                Text(verbatim: selection.root).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
            switch session.stage {
            case .choose:
                Text(label("chooseSource"))
                HStack {
                    Button(label("folder")) { pick(.folder) }
                    Button(label("paper")) { pick(.paper) }
                    Button(label("blank")) { session.blank() }
                }.disabled(session.busy)
            case .stale: EmptyView()
            case .existing:
                Text(String(format: label("existing"), session.existingProject.map { displayProjectName($0.name) } ?? ""))
            case .blank:
                TextField(localized("projects.name"), text: $session.title)
            case .files:
                Text(label("chooseFiles")).font(.headline)
                ScrollView {
                    VStack(alignment: .leading) {
                        ForEach(session.paths, id: \.self) { path in
                            Toggle(isOn: Binding(get: { session.checked.contains(path) },
                                                 set: { session.check(path, keep: $0) })) {
                                Text(verbatim: path)
                            }.toggleStyle(.checkbox)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.disabled(session.busy)
                if session.mode == .folder {
                    Button(label("addFiles"), action: addFiles).disabled(session.busy)
                }
            case .preview:
                Text(label("preview")).font(.headline)
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        ForEach(session.files, id: \.path) { file in
                            VStack(alignment: .leading, spacing: 5) {
                                Text(verbatim: file.path).bold()
                                Text(status(for: file)).font(.caption).foregroundStyle(.secondary)
                                if let text = file.text { Text(verbatim: text).textSelection(.enabled) }
                                ForEach(file.pages ?? [], id: \.page) { page in
                                    Text(String(format: label("page"), page.page)).font(.caption.bold())
                                    Text(verbatim: page.text).textSelection(.enabled)
                                }
                            }
                            Divider()
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }
                if !session.models.isEmpty {
                    Picker(label("model"), selection: $session.model) {
                        ForEach(session.models, id: \.self) { Text(verbatim: $0).tag($0) }
                    }.disabled(session.busy)
                }
            case .review:
                draftEditor.disabled(session.frozen != nil)
            }
            if session.busy {
                HStack {
                    ProgressView().controlSize(.small)
                    Text(label("working")).font(.caption)
                }
            }
            if !session.notice.isEmpty {
                Text(localized(session.notice)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            Divider()
            HStack {
                Button(localized(session.frozen != nil && session.stage == .review ? "intake.close" : "cancel")) { session.cancel() }
                    .keyboardShortcut(.cancelAction)
                    .disabled(session.busy && session.frozen != nil)
                Spacer()
                actions
            }
        }
        .padding(22)
        .frame(width: 610, height: [.files, .preview, .review].contains(session.stage) ? 480 : 200)
    }

    @ViewBuilder private var actions: some View {
        switch session.stage {
        case .choose: EmptyView()
        case .stale:
            Button(label("chooseAgain")) { session.restart() }.keyboardShortcut(.defaultAction)
        case .existing:
            Button(localized("open")) { session.reopen() }.keyboardShortcut(.defaultAction)
        case .blank:
            Button(localized("projects.create")) { session.createBlank() }
                .keyboardShortcut(.defaultAction).disabled(!session.validTitle)
        case .files, .preview:
            Button(label(session.mode == .folder ? "manualFolder" : "blank")) { session.manual() }.disabled(session.busy)
            if session.stage == .files {
                Button(label("preview")) { session.preview() }
                    .keyboardShortcut(.defaultAction).disabled(session.checked.isEmpty || session.busy)
            } else {
                if session.mode == .folder {
                    Button(label("changeFiles")) { session.backToFiles() }.disabled(session.busy)
                }
                Button(label("generate")) { session.generate() }
                    .keyboardShortcut(.defaultAction).disabled(session.busy || !session.models.contains(session.model))
            }
        case .review:
            Button(label(session.frozen == nil ? "confirm" : "retry")) { session.confirm() }
                .keyboardShortcut(.defaultAction).disabled(session.busy)
        }
    }

    private func status(for file: IntakePreview) -> String {
        if let count = file.page_count, let through = file.pages_included_through, file.status == "available" {
            return String(format: label("pagesThrough"), through, count)
        }
        let key = "intake.status." + file.status
        let value = localized(key)
        return value == key ? label("unavailable") : value
    }

    private var draftEditor: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                Text(localized("projects.name")).font(.headline)
                TextField(localized("projects.name"), text: $session.title)
                Text(label("question")).font(.headline)
                TextField(label("question"), text: $session.question, axis: .vertical)
                Text(label("items")).font(.headline)
                ForEach($session.items) { $item in
                    VStack(alignment: .leading) {
                        Toggle(localized("intake.kind." + item.kind), isOn: Binding(
                            get: { session.keptItems.contains(item.id) }, set: { session.keepItem(item.id, $0) }
                        )).toggleStyle(.checkbox)
                        TextField(label("wording"), text: $item.label, axis: .vertical)
                            .disabled(!session.keptItems.contains(item.id))
                        Text(verbatim: item.source.path + (item.source.page.map { " · " + String(format: label("page"), $0) } ?? ""))
                            .font(.caption).foregroundStyle(.secondary)
                        Text(verbatim: item.source.quote).textSelection(.enabled)
                    }
                    Divider()
                }
                if !session.links.isEmpty { Text(label("links")).font(.headline) }
                ForEach(session.links, id: \.self) { link in
                    Toggle(isOn: Binding(get: { session.keptLinks.contains(link) },
                                         set: { session.keepLink(link, $0) })) {
                        Text(String(format: label("depends"), wording(link.from), wording(link.to)))
                    }.toggleStyle(.checkbox).disabled(!session.keptItems.contains(link.from) || !session.keptItems.contains(link.to))
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func wording(_ id: String) -> String { session.items.first { $0.id == id }?.label ?? id }
}

@MainActor
final class ProjectIntakePanel {
    let panel = NSPanel(contentRect: .zero, styleMask: [.titled], backing: .buffered, defer: false)
    let session: ProjectIntakeSession

    init(session: ProjectIntakeSession) {
        self.session = session
        panel.isReleasedWhenClosed = false
        let view = ProjectIntakeView(session: session, pick: { [weak self] in self?.pick($0) },
                                     addFiles: { [weak self] in self?.add() })
        panel.contentViewController = NSHostingController(rootView: view)
    }

    private func pick(_ mode: IntakeMode) {
        guard session.active, panel.attachedSheet == nil else { return }
        let picker = NSOpenPanel()
        picker.canChooseDirectories = mode == .folder
        picker.canChooseFiles = mode == .paper
        picker.canCreateDirectories = false
        picker.resolvesAliases = false
        if mode == .paper { picker.allowedContentTypes = [.pdf] }
        picker.beginSheetModal(for: panel) { [weak self] result in
            if result == .OK, let url = picker.url { self?.session.choose(mode, url: url) }
        }
    }

    private func add() {
        guard panel.attachedSheet == nil, let path = session.selection?.root else { return }
        let picker = NSOpenPanel()
        picker.canChooseDirectories = false
        picker.canChooseFiles = true
        picker.canCreateDirectories = false
        picker.resolvesAliases = false
        picker.allowsMultipleSelection = true
        picker.directoryURL = localDirectoryURL(path)
        picker.allowedContentTypes = ["md", "markdown", "txt", "tex", "lean", "pdf"].compactMap { UTType(filenameExtension: $0) }
        picker.beginSheetModal(for: panel) { [weak self] result in
            if result == .OK { self?.session.add(picker.urls) }
        }
    }
}
