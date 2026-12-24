import SwiftUI

// Mail being written: kept on the server as a draft (every device sees it), and Undo for the seconds after Send.

struct DraftSummary: Codable, Identifiable, Hashable {
    let id: Int
    let to: String
    let subject: String
    let snippet: String
    let updated: Double
    let files: Int
    let error: String?
}

struct DraftList: Codable { let drafts: [DraftSummary] }

struct DraftFile: Codable { let id: Int; let name: String; let type: String?; let size: Int }

struct DraftDetail: Codable {
    let id: Int
    let accountId: Int?
    let to: String
    let cc: String
    let bcc: String
    let subject: String
    let html: String
    let quote: String
    let text: String
    let signed: Bool
    let formatted: Bool
    let mode: String
    let sourceId: Int?
    let includeAttachments: Bool
    let rev: Int
    let error: String?
    let files: [DraftFile]
}

struct DraftSaved: Codable { let id: Int; let rev: Int }
struct DraftFileSaved: Codable { let id: Int }
struct SendResult: Codable { let ok: Bool?; let undo: Int?; let draft: Int?; let wait: Double? }
struct UndoSendResult: Codable { let draft: Int? }

/// Saves one message being written, one save at a time.
@MainActor
final class DraftKeeper: ObservableObject {
    @Published var saved = false
    private(set) var id: Int?
    private var rev: Int?
    private var uploaded: [UUID: Int] = [:]   // a file in the composer -> its id on the server
    private var running: Task<Bool, Never>?
    private var closed = false

    func opened(_ d: DraftDetail, files: [UUID: Int]) {
        id = d.id
        rev = d.rev
        uploaded = files
    }

    /// True once this content is on the server.
    func save(_ content: [String: Any], files: [OutgoingFile]) async -> Bool {
        let before = running
        let task = Task { () -> Bool in
            _ = await before?.value
            if closed { return false }
            return await write(content, files)
        }
        running = task
        return await task.value
    }

    /// No more saves; waits for the one under way.
    func close() async {
        closed = true
        _ = await running?.value
    }

    func reopen() { closed = false }

    private func write(_ content: [String: Any], _ files: [OutgoingFile]) async -> Bool {
        do {
            var body = content
            if let id { body["id"] = id }
            if let rev { body["rev"] = rev }
            var r: DraftSaved
            do {
                r = try await API.post("api/drafts", body, as: DraftSaved.self)
            } catch let e as APIError where id != nil && (e.status == 409 || e.status == 404) {
                // changed or deleted on another device meanwhile: nothing is overwritten, this becomes a draft of its own
                id = nil
                rev = nil
                uploaded = [:]
                r = try await API.post("api/drafts", content, as: DraftSaved.self)
            }
            id = r.id
            rev = r.rev
            for (local, remote) in uploaded where !files.contains(where: { $0.id == local }) {
                try await API.send("DELETE", "api/drafts/\(r.id)/files/\(remote)")
                uploaded[local] = nil
            }
            for f in files where uploaded[f.id] == nil {
                let data = try await API.request("POST", "api/drafts/\(r.id)/files",
                                                 body: ["name": f.name, "type": f.type, "data": f.data.base64EncodedString()], timeout: 300)
                uploaded[f.id] = try API.decoder.decode(DraftFileSaved.self, from: data).id
            }
            saved = true
            return true
        } catch {
            saved = false
            return false
        }
    }
}

/// The Drafts mailbox.
struct DraftsList: View {
    var onMenu: () -> Void
    @EnvironmentObject var model: AppModel
    @EnvironmentObject var store: MailStore
    @State private var error: String?

    var body: some View {
        List {
            ForEach(store.drafts) { d in
                Button { model.compose = .saved(d.id) } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        HStack {
                            Text(d.to.isEmpty ? "No recipient yet" : "To: " + d.to).font(.body.weight(.medium)).lineLimit(1)
                            Spacer()
                            if d.files > 0 { Image(systemName: "paperclip").font(.caption).foregroundStyle(.secondary) }
                            Text(MessageRow.when(Date(timeIntervalSince1970: d.updated))).font(.subheadline).foregroundStyle(.secondary)
                        }
                        Text(d.subject.isEmpty ? "(no subject)" : d.subject).font(.subheadline).lineLimit(1)
                        if let e = d.error {
                            Text("Not sent: " + e).font(.subheadline).foregroundStyle(.red).lineLimit(2)
                        } else {
                            Text(d.snippet).font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .listRowBackground(Color.clear)
                .swipeActions {
                    Button(role: .destructive) { Task { await delete(d) } } label: { Label("Delete", systemImage: "trash") }
                }
            }
            if let error { Text(error).foregroundStyle(.red).listRowBackground(Color.clear) }
        }
        .listStyle(.plain)
        .silkBackground()
        .overlay { if store.drafts.isEmpty { ContentUnavailableView("No drafts", systemImage: "doc") } }
        .animation(.smooth, value: store.drafts)
        .navigationTitle("Drafts")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await store.loadDrafts() }
        .task { await store.loadDrafts() }
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                Button(action: onMenu) { Label("Mailboxes", systemImage: "sidebar.left") }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button { model.compose = .new(accountId: nil) } label: { Label("New message", systemImage: "square.and.pencil") }
            }
        }
    }

    private func delete(_ d: DraftSummary) async {
        do {
            try await API.send("DELETE", "api/drafts/\(d.id)")
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        await store.loadDrafts()
    }
}

/// A line at the bottom of the app with one button: Undo for a send, or for a change to the calendar.
struct AppNotice: Identifiable {
    let id = UUID()
    let text: String
    var button: String?
    var run: (@MainActor () -> Void)?
}

struct NoticeBar: View {
    let notice: AppNotice
    let close: () -> Void

    var body: some View {
        HStack {
            Text(notice.text).font(.subheadline.weight(.medium)).lineLimit(3)
            Spacer()
            if let button = notice.button {
                Button(button) {
                    close()
                    notice.run?()
                }
                .bold()
            }
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 12)
        .glassEffect(.regular, in: .rect(cornerRadius: 22))
        .padding(.horizontal, 16)
        .padding(.bottom, 62)   // clear of the tab bar
    }
}
