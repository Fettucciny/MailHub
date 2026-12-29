import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

/// A file or photo added to the message being written.
struct OutgoingFile: Identifiable {
    let id = UUID()
    let name: String
    let type: String
    let data: Data
}

/// New mail, reply, reply all, forward. The typed text goes first; the quoted original (as the server
/// prepares it, `/api/messages/{id}/quote`) follows, as in the web GUI.
struct ComposeView: View {
    enum Draft: Identifiable, Hashable {
        case new(accountId: Int?)
        case reply(Int, all: Bool)
        case forward(Int)
        case saved(Int)   // a draft on the server

        var id: String {
            switch self {
            case .new(let a): "new-\(a ?? 0)"
            case .reply(let m, let all): "reply-\(m)-\(all)"
            case .forward(let m): "fwd-\(m)"
            case .saved(let d): "draft-\(d)"
            }
        }
    }

    let draft: Draft
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject var model: AppModel
    @State private var accounts: [Account] = []
    @State private var accountId: Int?
    @State private var to = ""
    @State private var cc = ""
    @State private var bcc = ""
    @State private var showCc = false
    @State private var subject = ""
    @State private var text = ""
    @State private var quoteHtml = ""
    @State private var withSignature = true
    @State private var sending = false
    @State private var error: String?
    @State private var suggestions: [ContactHit] = []
    @State private var files: [OutgoingFile] = []
    @State private var pickFiles = false
    @State private var pickPhotos = false
    @State private var photos: [PhotosPickerItem] = []
    @State private var loadingFiles = false
    /// The forwarded message's own attachments; the server adds them.
    @State private var forwarded: [Attachment] = []
    /// The server takes about 40 MB in one message.
    private static let maxBytes = 40_000_000
    @FocusState private var focus: Field?
    @Environment(\.scenePhase) private var phase
    @StateObject private var keeper = DraftKeeper()
    /// new, reply, replyall or forward, and the mail it answers or forwards.
    @State private var mode = "new"
    @State private var sourceId: Int?
    /// The draft as it was opened: its HTML (formatting, an edited signature) is kept until the text is edited here.
    @State private var original: DraftDetail?
    @State private var ready = false
    @State private var lastSaved = ""
    @State private var askClose = false
    @AppStorage("composeChain") private var showChain = false

    private enum Field: Hashable { case to, cc, bcc, subject, body }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    if accounts.count > 1 {
                        Picker("From", selection: $accountId) {
                            ForEach(accounts) { a in
                                Label { Text(a.email) } icon: { ProviderIcon(provider: a.provider, size: 18) }
                                    .tag(Optional(a.id))
                            }
                        }
                    }
                    address("To", $to, .to)
                    if showCc || !cc.isEmpty || !bcc.isEmpty {
                        address("Cc", $cc, .cc).transition(.move(edge: .top).combined(with: .opacity))
                        address("Bcc", $bcc, .bcc).transition(.move(edge: .top).combined(with: .opacity))
                    }
                    ForEach(suggestions, id: \.email) { s in
                        Button { pick(s) } label: {
                            VStack(alignment: .leading) {
                                Text(s.name ?? s.email)
                                if s.name != nil { Text(s.email).font(.caption).foregroundStyle(.secondary) }
                            }
                        }
                        .transition(.opacity)
                    }
                    TextField("Subject", text: $subject).focused($focus, equals: .subject)
                }
                .silkRows()
                Section {
                    TextField("Message", text: $text, axis: .vertical)
                        .lineLimit(8...)
                        .focused($focus, equals: .body)
                    if let o = original, o.formatted {
                        Text(untouched(o) ? "Written on the PC with formatting. Editing the text here makes it plain."
                                            : "This text is plain now: the formatting from the PC is gone.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    if let sig = signature {
                        Toggle(isOn: $withSignature.animation(.smooth)) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("Signature").font(.footnote).foregroundStyle(.secondary)
                                Text(Signature.text(sig))
                                    .font(.subheadline)
                                    .foregroundStyle(withSignature ? .primary : .tertiary)
                                    .lineLimit(6)
                            }
                        }
                        .tint(Theme.seal)
                    }
                    if !quoteHtml.isEmpty {
                        Label(isForward ? "The forwarded message is included below your text"
                                        : "The original message is quoted below your text",
                              systemImage: "text.quote")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
                .silkRows()
                attachments.silkRows()
                chain.silkRows()
                if let error {
                    Section { Text(error).foregroundStyle(.red) }
                    .silkRows()
                }
            }
            .silkBackground()
            .animation(.smooth, value: suggestions)
            .animation(.smooth, value: showCc)
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(role: .cancel) {
                        if ready && fingerprint != lastSaved || keeper.id != nil { askClose = true } else { dismiss() }
                    } label: { Label("Close", systemImage: "xmark") }
                    .confirmationDialog("Keep this message?", isPresented: $askClose, titleVisibility: .visible) {
                        Button("Save draft") { Task { await keep() } }
                        Button("Delete draft", role: .destructive) { Task { await discard() } }
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button { Task { await send() } } label: {
                        if sending { ProgressView() } else { Label("Send", systemImage: "paperplane.fill") }
                    }
                    .buttonStyle(.glassProminent)
                    .disabled(!ready || sending || loadingFiles || tooBig != nil || to.trimmingCharacters(in: .whitespaces).isEmpty && cc.isEmpty && bcc.isEmpty || accountId == nil)
                }
            }
            .task { await prepare() }
            // saved a moment after each change, and at once when the app goes to the background
            .task(id: fingerprint) {
                guard ready, fingerprint != lastSaved else { return }
                try? await Task.sleep(for: .seconds(1.5))
                if !Task.isCancelled { await saveDraft() }
            }
            .onChange(of: phase) { _, p in if p == .background { Task { await saveDraft() } } }
            .photosPicker(isPresented: $pickPhotos, selection: $photos, matching: .any(of: [.images, .videos]),
                          preferredItemEncoding: .compatible)
            .onChange(of: photos) { _, items in
                guard !items.isEmpty else { return }
                photos = []
                Task { await addPhotos(items) }
            }
            .fileImporter(isPresented: $pickFiles, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
                switch result {
                case .success(let urls): Task { await addFiles(urls) }
                case .failure(let e): self.error = e.localizedDescription
                }
            }
        }
        .interactiveDismissDisabled(ready && fingerprint != lastSaved || keeper.id != nil || sending)
    }

    /// While answering: the rest of the conversation, to read.
    @ViewBuilder private var chain: some View {
        if let sourceId, mode == "reply" || mode == "replyall" {
            Section {
                Toggle("Show the whole email chain", isOn: $showChain.animation(.smooth)).tint(Theme.seal)
                if showChain { EmailChain(messageId: sourceId) }
            } footer: {
                if showChain { Text("Only you see this. It isn't added to your reply.") }
            }
        }
    }

    private var attachments: some View {
        Section {
            if !forwarded.isEmpty {
                HStack {
                    Label(forwarded.count == 1 ? forwarded[0].name ?? "Attachment" : "\(forwarded.count) forwarded attachments",
                          systemImage: "arrowshape.turn.up.right")
                        .lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Text(Int64(forwardedBytes), format: .byteCount(style: .file))
                        .font(.footnote).foregroundStyle(.secondary)
                    Button { withAnimation(.smooth) { forwarded = [] } } label: {
                        Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("Remove the forwarded attachments")
                }
            }
            ForEach(files) { f in
                HStack {
                    Label(f.name, systemImage: f.type.hasPrefix("image/") ? "photo" : "doc")
                        .lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Text(Int64(f.data.count), format: .byteCount(style: .file))
                        .font(.footnote).foregroundStyle(.secondary)
                    Button { withAnimation(.smooth) { files.removeAll { $0.id == f.id } } } label: {
                        Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("Remove \(f.name)")
                }
            }
            Menu {
                Button { pickPhotos = true } label: { Label("Photos", systemImage: "photo.on.rectangle") }
                Button { pickFiles = true } label: { Label("Files", systemImage: "folder") }
            } label: {
                HStack {
                    Label("Attach", systemImage: "paperclip")
                    if loadingFiles { Spacer(); ProgressView() }
                }
            }
            if let tooBig { Text(tooBig).font(.footnote).foregroundStyle(.red) }
        }
    }

    private var forwardedBytes: Int { forwarded.reduce(0) { $0 + ($1.size ?? 0) } }

    /// Set when more is attached than the From account's provider takes; sending waits until it fits.
    private var tooBig: String? {
        let size = files.reduce(forwardedBytes) { $0 + $1.data.count }
        guard let account = accounts.first(where: { $0.id == accountId }),
              let limit = account.attachLimit, size > limit else { return nil }
        let who = account.attachLimitOf.flatMap { $0.isEmpty ? nil : $0 } ?? "MailHub"
        let megabytes = (Double(size) / 1_000_000).formatted(.number.precision(.fractionLength(1)))
        let other = accounts.contains { ($0.attachLimit ?? 0) >= size } ? " or send from another account" : ""
        return "Too big for \(who): \(megabytes) MB attached, and the limit is \(limit / 1_000_000) MB. Remove something\(other)."
    }

    private func add(_ name: String, _ type: UTType?, _ data: Data) {
        guard files.reduce(data.count, { $0 + $1.data.count }) <= Self.maxBytes else {
            error = "\(name) is too big: attachments can be 40 MB in all"
            return
        }
        withAnimation(.smooth) {
            files.append(OutgoingFile(name: name, type: type?.preferredMIMEType ?? "application/octet-stream", data: data))
        }
    }

    private func addPhotos(_ items: [PhotosPickerItem]) async {
        loadingFiles = true
        error = nil
        defer { loadingFiles = false }
        for item in items {
            var type = item.supportedContentTypes.first { $0.preferredMIMEType != nil }
            let isVideo = type?.conforms(to: .movie) ?? false
            guard let data = try? await item.loadTransferable(type: Data.self) else {
                error = "Couldn't load a photo"
                continue
            }
            // the picker converts HEIC to JPEG for us, but may still list the original type
            if data.starts(with: [0xFF, 0xD8, 0xFF]) { type = .jpeg }
            let number = files.count + 1
            add("\(isVideo ? "Video" : "Photo") \(number).\(type?.preferredFilenameExtension ?? "jpg")", type, data)
        }
    }

    private func addFiles(_ urls: [URL]) async {
        loadingFiles = true
        error = nil
        defer { loadingFiles = false }
        for url in urls {
            // off the main thread: a file in iCloud Drive may have to download first
            let data = await Task.detached { () -> Data? in
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                return try? Data(contentsOf: url)
            }.value
            guard let data else {
                error = "Couldn't read \(url.lastPathComponent)"
                continue
            }
            add(url.lastPathComponent, UTType(filenameExtension: url.pathExtension), data)
        }
    }

    /// The From account's signature (HTML), if it has one.
    private var signature: String? {
        guard let s = accounts.first(where: { $0.id == accountId })?.signature, !s.isEmpty else { return nil }
        return s
    }

    private var isForward: Bool { mode == "forward" }
    private var title: String {
        switch mode {
        case "reply": "Reply"
        case "replyall": "Reply all"
        case "forward": "Forward"
        default: "New message"
        }
    }

    // ------------------------------------------------------------ the draft
    private func untouched(_ d: DraftDetail) -> Bool {
        d.text == text && d.signed == withSignature && (d.accountId == nil || d.accountId == accountId)
    }

    /// The typed text (and signature) as HTML, without the quoted mail.
    private var html: String {
        if let o = original, untouched(o) { return o.html }
        return "<div>\(Signature.html(text))</div>"
            + (withSignature ? signature.map { "<br><div class=\"mh-signature\">\($0)</div>" } ?? "" : "")
    }

    private var content: [String: Any] {
        var c: [String: Any] = ["to": to, "cc": cc, "bcc": bcc, "subject": subject, "html": html, "quote": quoteHtml,
                                "mode": mode, "include_attachments": !forwarded.isEmpty]
        if let accountId { c["account_id"] = accountId }
        if let sourceId { c["source_id"] = sourceId }
        return c
    }

    private var fingerprint: String {
        ([to, cc, bcc, subject, text, "\(accountId ?? 0)", "\(withSignature)", "\(forwarded.count)"] + files.map(\.id.uuidString))
            .joined(separator: "\u{1}")
    }

    @discardableResult
    private func saveDraft() async -> Bool {
        let now = fingerprint
        guard ready, now != lastSaved else { return true }
        let ok = await keeper.save(content, files: files)
        if ok { lastSaved = now }
        return ok
    }

    private func keep() async {
        if await saveDraft() {
            dismiss()
        } else {
            withAnimation(.smooth) { error = "Couldn't save this draft. Check the connection and try again." }
        }
    }

    private func discard() async {
        await keeper.close()
        if let id = keeper.id { try? await API.send("DELETE", "api/drafts/\(id)") }
        dismiss()
    }

    @ViewBuilder private func address(_ label: String, _ value: Binding<String>, _ field: Field) -> some View {
        HStack {
            Text(label).foregroundStyle(.secondary).frame(width: 34, alignment: .leading)
            TextField("", text: value)
                .keyboardType(.emailAddress)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($focus, equals: field)
                .onChange(of: value.wrappedValue) { _, v in Task { await suggest(v) } }
            if field == .to && !showCc {
                Button("Cc") { withAnimation(.smooth) { showCc = true } }.font(.footnote)
            }
        }
    }

    private func suggest(_ value: String) async {
        let part = value.split(separator: ",").last.map { $0.trimmingCharacters(in: .whitespaces) } ?? ""
        guard part.count >= 2, !part.contains("@") || !part.contains(".") else { suggestions = []; return }
        try? await Task.sleep(for: .milliseconds(200))
        if let r = try? await API.get("api/contacts?q=\(API.q(part))", as: ContactList.self) {
            suggestions = Array(r.people.prefix(4))
        }
    }

    private func pick(_ s: ContactHit) {
        let target: Binding<String> = focus == .cc ? $cc : focus == .bcc ? $bcc : $to
        var parts = target.wrappedValue.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
        if !parts.isEmpty { parts.removeLast() }
        parts.append(s.name.map { "\($0) <\(s.email)>" } ?? s.email)
        target.wrappedValue = parts.joined(separator: ", ") + ", "
        suggestions = []
    }

    private func prepare() async {
        guard !ready else { return }
        accounts = (try? await API.get("api/accounts", as: [Account].self)) ?? []
        let source: Int
        switch draft {
        case .new(let a):
            accountId = a ?? accounts.first?.id
            focus = .to
            start()
            return
        case .saved(let id):
            await open(id)
            return
        case .reply(let id, let all):
            source = id
            mode = all ? "replyall" : "reply"
        case .forward(let id):
            source = id
            mode = "forward"
        }
        sourceId = source
        let q: Quote
        do {
            q = try await API.get("api/messages/\(source)/quote", as: Quote.self)
        } catch {
            self.error = "Couldn't load the original message: " + error.localizedDescription
            return
        }
        accountId = q.accountId
        switch draft {
        case .forward:
            subject = q.subject.lowercased().hasPrefix("fwd:") ? q.subject : "Fwd: " + q.subject
            quoteHtml = q.forwardHtml
            forwarded = q.attachments ?? []
            focus = .to
        case .reply(_, let all):
            subject = q.subject.lowercased().hasPrefix("re:") ? q.subject : "Re: " + q.subject
            to = q.replyTo.map(Self.format).joined(separator: ", ")
            if all { cc = q.replyAllCc.map(Self.format).joined(separator: ", ") }
            quoteHtml = q.replyHtml
            focus = .body
        case .new, .saved:
            break
        }
        start()
    }

    /// From here on, changes are saved as a draft.
    private func start() {
        lastSaved = fingerprint
        ready = true
    }

    private func open(_ id: Int) async {
        do {
            let d = try await API.get("api/drafts/\(id)", as: DraftDetail.self)
            var loaded: [OutgoingFile] = []
            var ids: [UUID: Int] = [:]
            for f in d.files {
                let data = try await API.request("GET", "api/drafts/\(id)/files/\(f.id)", timeout: 300)
                let file = OutgoingFile(name: f.name, type: f.type ?? "application/octet-stream", data: data)
                loaded.append(file)
                ids[file.id] = f.id
            }
            mode = d.mode
            sourceId = d.sourceId
            accountId = d.accountId ?? accounts.first?.id
            to = d.to
            cc = d.cc
            bcc = d.bcc
            subject = d.subject
            text = d.text
            withSignature = d.signed
            quoteHtml = d.quote
            original = d
            files = loaded
            error = d.error.map { "Not sent: " + $0 }
            if d.mode == "forward", d.includeAttachments, let s = d.sourceId {
                forwarded = (try? await API.get("api/messages/\(s)/quote", as: Quote.self))?.attachments ?? []
            }
            keeper.opened(d, files: ids)
            focus = d.to.isEmpty ? .to : .body
            start()
        } catch {
            self.error = "Couldn't open this draft: " + error.localizedDescription
        }
    }

    static func format(_ p: Person) -> String {
        if let n = p.name, !n.isEmpty { return "\(n) <\(p.email)>" }
        return p.email
    }

    private func send() async {
        guard let accountId else { return }
        sending = true
        error = nil
        defer { sending = false }
        await keeper.close()   // a save still under way would bring the draft back after the send
        var kept = content
        if let id = keeper.id { kept["id"] = id }
        var body: [String: Any] = ["account_id": accountId, "to": to, "cc": cc, "bcc": bcc, "subject": subject,
                                   "html": html + (quoteHtml.isEmpty ? "" : "<br>" + quoteHtml),
                                   "undo_s": 10, "draft": kept]
        if !files.isEmpty {
            body["attachments"] = files.map { ["name": $0.name, "type": $0.type, "data": $0.data.base64EncodedString()] }
        }
        if let sourceId {
            if mode == "forward" {
                body["forward_of"] = sourceId
                body["include_attachments"] = !forwarded.isEmpty
            } else {
                body["reply_to_id"] = sourceId
            }
        }
        do {
            let data = try await API.request("POST", "api/send", body: body, timeout: files.isEmpty ? 30 : 300)
            dismiss()
            model.mailChanged()
            if let r = try? API.decoder.decode(SendResult.self, from: data) { model.sent(r) }
        } catch {
            keeper.reopen()
            withAnimation(.smooth) { self.error = error.localizedDescription }
        }
    }
}
