import SwiftUI

/// New mail, reply, reply all, forward. The typed text goes first; the quoted original (as the server
/// prepares it, `/api/messages/{id}/quote`) follows, as in the web GUI.
struct ComposeView: View {
    enum Draft: Identifiable, Hashable {
        case new(accountId: Int?)
        case reply(Int, all: Bool)
        case forward(Int)

        var id: String {
            switch self {
            case .new(let a): "new-\(a ?? 0)"
            case .reply(let m, let all): "reply-\(m)-\(all)"
            case .forward(let m): "fwd-\(m)"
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
    @State private var showCc = false
    @State private var subject = ""
    @State private var text = ""
    @State private var quoteHtml = ""
    @State private var withSignature = true
    @State private var sending = false
    @State private var error: String?
    @State private var suggestions: [ContactHit] = []
    @FocusState private var focus: Field?

    private enum Field: Hashable { case to, cc, subject, body }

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
                    if showCc || !cc.isEmpty {
                        address("Cc", $cc, .cc).transition(.move(edge: .top).combined(with: .opacity))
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
                    Button(role: .cancel) { dismiss() } label: { Label("Cancel", systemImage: "xmark") }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button { Task { await send() } } label: {
                        if sending { ProgressView() } else { Label("Send", systemImage: "paperplane.fill") }
                    }
                    .buttonStyle(.glassProminent)
                    .disabled(sending || to.trimmingCharacters(in: .whitespaces).isEmpty && cc.isEmpty || accountId == nil)
                }
            }
            .task { await prepare() }
        }
        .interactiveDismissDisabled(!text.isEmpty)
    }

    /// The From account's signature (HTML), if it has one.
    private var signature: String? {
        guard let s = accounts.first(where: { $0.id == accountId })?.signature, !s.isEmpty else { return nil }
        return s
    }

    private var isForward: Bool { if case .forward = draft { true } else { false } }
    private var title: String {
        switch draft {
        case .new: "New message"
        case .reply(_, let all): all ? "Reply all" : "Reply"
        case .forward: "Forward"
        }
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
        let target: Binding<String> = focus == .cc ? $cc : $to
        var parts = target.wrappedValue.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
        if !parts.isEmpty { parts.removeLast() }
        parts.append(s.name.map { "\($0) <\(s.email)>" } ?? s.email)
        target.wrappedValue = parts.joined(separator: ", ") + ", "
        suggestions = []
    }

    private func prepare() async {
        accounts = (try? await API.get("api/accounts", as: [Account].self)) ?? []
        let source: Int
        switch draft {
        case .new(let a):
            accountId = a ?? accounts.first?.id
            focus = .to
            return
        case .reply(let id, _), .forward(let id):
            source = id
        }
        guard let q = try? await API.get("api/messages/\(source)/quote", as: Quote.self) else { return }
        accountId = q.accountId
        switch draft {
        case .forward:
            subject = q.subject.lowercased().hasPrefix("fwd:") ? q.subject : "Fwd: " + q.subject
            quoteHtml = q.forwardHtml
            focus = .to
        case .reply(_, let all):
            subject = q.subject.lowercased().hasPrefix("re:") ? q.subject : "Re: " + q.subject
            to = q.replyTo.map(Self.format).joined(separator: ", ")
            if all { cc = q.replyAllCc.map(Self.format).joined(separator: ", ") }
            quoteHtml = q.replyHtml
            focus = .body
        case .new:
            break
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
        let typed = text.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;").replacingOccurrences(of: "\n", with: "<br>")
        var body: [String: Any] = ["account_id": accountId, "to": to, "cc": cc, "subject": subject,
                                   "html": "<div>\(typed)</div>"
                                       + (withSignature ? signature.map { "<br><div class=\"mh-signature\">\($0)</div>" } ?? "" : "")
                                       + (quoteHtml.isEmpty ? "" : "<br>" + quoteHtml)]
        switch draft {
        case .reply(let id, _): body["reply_to_id"] = id
        case .forward(let id): body["forward_of"] = id
        case .new: break
        }
        do {
            try await API.send("POST", "api/send", body)
            model.mailChanged()
            dismiss()
        } catch {
            withAnimation(.smooth) { self.error = error.localizedDescription }
        }
    }
}
