import SwiftUI

/// Which messages a list shows: a combined view of every account ("inbox", "unread", "flagged") or one folder.
enum Mailbox: Hashable {
    case combined(String, String)   // view, title
    case folder(Folder, Account)

    var title: String {
        switch self {
        case .combined(_, let t): t
        case .folder(let f, let a): f.special == "inbox" ? a.email : f.name
        }
    }
    var query: String {
        switch self {
        case .combined(let v, _): v
        case .folder(let f, _): String(f.id)
        }
    }
}

@MainActor
final class MailStore: ObservableObject {
    @Published var accounts: [Account] = []
    @Published var loaded = false
    @Published var error: String?

    func load() async {
        do {
            let list = try await API.get("api/folders", as: [Account].self)
            withAnimation(.smooth) {
                accounts = list
                loaded = true
                error = nil
            }
        } catch {
            withAnimation(.smooth) { self.error = error.localizedDescription }
        }
    }

    var unreadInboxes: Int { accounts.compactMap(\.inbox).reduce(0) { $0 + $1.unread } }
    func account(_ id: Int) -> Account? { accounts.first { $0.id == id } }
}

struct MailRoot: View {
    @EnvironmentObject var model: AppModel
    @StateObject private var store = MailStore()
    @State private var path = NavigationPath()

    var body: some View {
        NavigationStack(path: $path) {
            MailboxList()
                .navigationDestination(for: Mailbox.self) { MessageList(mailbox: $0) }
                .navigationDestination(for: MessageSummary.self) { MessageView(id: $0.id, summary: $0) }
                .navigationDestination(for: Int.self) { MessageView(id: $0, summary: nil) }
        }
        .environmentObject(store)
        .task { await store.load() }
        .onChange(of: model.mailVersion) { Task { await store.load() } }
        .onChange(of: model.openMessage) { _, id in
            guard let id else { return }
            model.openMessage = nil
            var p = NavigationPath()
            p.append(Mailbox.combined("inbox", "All inboxes"))
            p.append(id)
            path = p
        }
    }
}

// ------------------------------------------------------------------ mailboxes
struct MailboxList: View {
    @EnvironmentObject var store: MailStore
    /// Accounts whose folders are shown; collapsed by default.
    @State private var open: Set<Int> = []

    var body: some View {
        List {
            Section {
                NavigationLink(value: Mailbox.combined("inbox", "All inboxes")) {
                    MailboxRow(title: "All inboxes", count: store.unreadInboxes) {
                        Image(systemName: "tray.2.fill").foregroundStyle(.tint)
                    }
                }
                ForEach(store.accounts) { a in
                    if let inbox = a.inbox {
                        NavigationLink(value: Mailbox.folder(inbox, a)) {
                            MailboxRow(title: a.email, count: inbox.unread) {
                                ProviderIcon(provider: a.provider, size: 22)
                            }
                        }
                        .padding(.leading, 14)
                    }
                }
                NavigationLink(value: Mailbox.combined("unread", "Unread")) {
                    MailboxRow(title: "Unread", count: 0) {
                        Image(systemName: "envelope.badge.fill").foregroundStyle(.blue)
                    }
                }
                NavigationLink(value: Mailbox.combined("flagged", "Flagged")) {
                    MailboxRow(title: "Flagged", count: 0) {
                        Image(systemName: "flag.fill").foregroundStyle(.orange)
                    }
                }
            }
            .silkRows()
            Section("Accounts") {
                ForEach(store.accounts) { a in
                    DisclosureGroup(isExpanded: Binding(
                        get: { open.contains(a.id) },
                        set: { on in withAnimation(.smooth) { if on { open.insert(a.id) } else { open.remove(a.id) } } })
                    ) {
                        ForEach(a.folders ?? []) { f in
                            NavigationLink(value: Mailbox.folder(f, a)) {
                                MailboxRow(title: f.name, count: f.special == "junk" || f.special == "trash" ? 0 : f.unread) {
                                    Image(systemName: Self.symbol(f.special)).foregroundStyle(.secondary)
                                }
                            }
                        }
                    } label: {
                        HStack(spacing: 12) {
                            ProviderIcon(provider: a.provider, size: 26)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(a.name?.isEmpty == false ? a.name! : a.email).lineLimit(1)
                                if a.name?.isEmpty == false {
                                    Text(a.email).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                                }
                            }
                            if a.status == "error" {
                                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                            }
                        }
                        .contentShape(Rectangle())
                        .onTapGesture {
                            withAnimation(.smooth) {
                                if open.contains(a.id) { open.remove(a.id) } else { open.insert(a.id) }
                            }
                        }
                    }
                }
            }
            .silkRows()
            if let e = store.error {
                Section { Label(e, systemImage: "wifi.exclamationmark").foregroundStyle(.secondary) }
                .silkRows()
            }
        }
        .silkBackground()
        .overlay {
            if !store.loaded && store.error == nil { ProgressView() }
        }
        .navigationTitle("Mail")
        .refreshable { await store.load() }
        .animation(.smooth, value: store.accounts)
    }

    static func symbol(_ special: String?) -> String {
        switch special {
        case "inbox": "tray"
        case "drafts": "doc"
        case "sent": "paperplane"
        case "archive": "archivebox"
        case "junk": "xmark.bin"
        case "trash": "trash"
        default: "folder"
        }
    }
}

struct MailboxRow<Icon: View>: View {
    let title: String
    let count: Int
    @ViewBuilder let icon: Icon

    var body: some View {
        HStack(spacing: 12) {
            icon.frame(width: 26)
            Text(title).lineLimit(1)
            Spacer()
            if count > 0 {
                Text("\(count)")
                    .font(.subheadline.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .contentTransition(.numericText())
            }
        }
    }
}

// ------------------------------------------------------------------ message list
struct MessageList: View {
    let mailbox: Mailbox
    @EnvironmentObject var model: AppModel
    @EnvironmentObject var store: MailStore
    @State private var messages: [MessageSummary] = []
    @State private var more = false
    @State private var loading = true
    @State private var error: String?
    @State private var undo: (text: String, token: String)?
    @State private var composing = false
    @State private var searchText = ""
    @State private var results: [MessageSummary]?

    private var shown: [MessageSummary] { results ?? messages }

    var body: some View {
        List {
            ForEach(shown) { m in
                NavigationLink(value: m) {
                    MessageRow(message: m, account: mailbox.isCombined ? store.account(m.accountId) : nil)
                }
                .swipeActions(edge: .leading, allowsFullSwipe: true) {
                    Button {
                        Task { await setSeen(m, !m.seen) }
                    } label: {
                        Label(m.seen ? "Unread" : "Read", systemImage: m.seen ? "envelope.badge" : "envelope.open")
                    }
                    .tint(.blue)
                }
                .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                    Button {
                        Task { await archive(m) }
                    } label: {
                        Label("Archive", systemImage: "archivebox")
                    }
                    .tint(.green)
                    Button {
                        Task { await flag(m) }
                    } label: {
                        Label(m.flagged ? "Unflag" : "Flag", systemImage: m.flagged ? "flag.slash" : "flag")
                    }
                    .tint(.orange)
                }
                .onAppear {
                    if m.id == messages.last?.id, more, results == nil { Task { await loadMore() } }
                }
                .listRowBackground(Color.clear)
            }
            if more && results == nil {
                HStack { Spacer(); ProgressView(); Spacer() }.listRowSeparator(.hidden)
            }
        }
        .listStyle(.plain)
        .silkBackground()
        .overlay {
            if loading && messages.isEmpty {
                ProgressView()
            } else if let error, messages.isEmpty {
                ContentUnavailableView("Can't load mail", systemImage: "wifi.exclamationmark", description: Text(error))
            } else if shown.isEmpty {
                ContentUnavailableView(results == nil ? "No mail" : "No results",
                                       systemImage: results == nil ? "tray" : "magnifyingglass")
            }
        }
        .animation(.smooth, value: shown)
        .navigationTitle(mailbox.title)
        .navigationBarTitleDisplayMode(.inline)
        .searchable(text: $searchText, prompt: "Search mail")
        .onSubmit(of: .search) { Task { await search() } }
        .onChange(of: searchText) { _, t in if t.isEmpty { withAnimation(.smooth) { results = nil } } }
        .refreshable { await load() }
        .task { await load() }
        .onChange(of: model.mailVersion) { Task { await load() } }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button { composing = true } label: { Image(systemName: "square.and.pencil") }
            }
        }
        .sheet(isPresented: $composing) { ComposeView(draft: .new(accountId: mailbox.accountId)) }
        .safeAreaInset(edge: .bottom) {
            if let undo {
                UndoBar(text: undo.text) {
                    Task { await doUndo(undo.token) }
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.spring(duration: 0.35), value: undo?.token)
    }

    private func load() async {
        do {
            let page = try await API.get("api/messages?folder=\(mailbox.query)&limit=60", as: MessagePage.self)
            withAnimation(.smooth) {
                messages = page.messages
                more = page.more
                error = nil
            }
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }

    private func loadMore() async {
        guard let last = messages.last else { return }
        if let page = try? await API.get(
            "api/messages?folder=\(mailbox.query)&limit=60&before_date=\(last.date ?? 0)&before_id=\(last.id)",
            as: MessagePage.self) {
            messages += page.messages.filter { n in !messages.contains { $0.id == n.id } }
            more = page.more
        }
    }

    private func search() async {
        let t = searchText.trimmingCharacters(in: .whitespaces)
        guard !t.isEmpty else { return }
        var path = "api/search?q=\(API.q(t))"
        if case .folder(let f, _) = mailbox { path += "&folder=\(f.id)" }
        if let page = try? await API.get(path, as: MessagePage.self) {
            withAnimation(.smooth) { results = page.messages }
        }
    }

    private func update(_ id: Int, _ change: (inout MessageSummary) -> Void) {
        if let i = messages.firstIndex(where: { $0.id == id }) { change(&messages[i]) }
        if let i = results?.firstIndex(where: { $0.id == id }) { change(&results![i]) }
    }

    private func setSeen(_ m: MessageSummary, _ seen: Bool) async {
        withAnimation(.smooth) { update(m.id) { $0.seen = seen } }
        do {
            try await API.send("POST", "api/actions", ["action": seen ? "read" : "unread", "ids": [m.id]])
            await store.load()
        } catch {
            withAnimation(.smooth) { update(m.id) { $0.seen = !seen } }
        }
    }

    private func flag(_ m: MessageSummary) async {
        let on = !m.flagged
        withAnimation(.smooth) { update(m.id) { $0.flagged = on } }
        if (try? await API.send("POST", "api/actions", ["action": on ? "flag" : "unflag", "ids": [m.id]])) == nil {
            withAnimation(.smooth) { update(m.id) { $0.flagged = !on } }
        }
    }

    private func archive(_ m: MessageSummary) async {
        let before = (messages, results)
        withAnimation(.smooth) {
            messages.removeAll { $0.id == m.id }
            results?.removeAll { $0.id == m.id }
        }
        do {
            let r = try await API.post("api/actions", ["action": "archive", "ids": [m.id]], as: ActionResult.self)
            if let token = r.undo { show(undo: "Archived", token: token) }
            await store.load()
        } catch {
            withAnimation(.smooth) { (messages, results) = before }
            self.error = error.localizedDescription
        }
    }

    private func show(undo text: String, token: String) {
        undo = (text, token)
        Task {
            try? await Task.sleep(for: .seconds(6))
            if undo?.token == token { undo = nil }
        }
    }

    private func doUndo(_ token: String) async {
        undo = nil
        try? await API.send("POST", "api/undo", ["token": token])
        await load()
        await store.load()
    }
}

extension Mailbox {
    var isCombined: Bool { if case .combined = self { true } else { false } }
    var accountId: Int? { if case .folder(_, let a) = self { a.id } else { nil } }
}

struct UndoBar: View {
    let text: String
    let action: () -> Void

    var body: some View {
        HStack {
            Text(text).font(.subheadline.weight(.medium))
            Spacer()
            Button("Undo", action: action).bold()
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 12)
        .glassEffect(.regular, in: .capsule)
        .padding(.horizontal, 16)
        .padding(.bottom, 8)
    }
}

struct MessageRow: View {
    let message: MessageSummary
    let account: Account?

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Circle()
                .fill(message.seen ? Color.clear : Theme.seal)
                .frame(width: 9, height: 9)
                .padding(.top, 6)
                .animation(.smooth, value: message.seen)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    if let account { ProviderIcon(provider: account.provider, size: 14) }
                    Text(message.sender)
                        .font(.body.weight(message.seen ? .regular : .semibold))
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    if message.flagged {
                        Image(systemName: "flag.fill").font(.caption).foregroundStyle(.orange)
                            .transition(.scale.combined(with: .opacity))
                    }
                    if message.hasAtt { Image(systemName: "paperclip").font(.caption).foregroundStyle(.secondary) }
                    Text(Self.when(message.when)).font(.subheadline).foregroundStyle(.secondary)
                }
                Text(message.subject.isEmpty ? "(no subject)" : message.subject)
                    .font(.subheadline.weight(message.seen ? .regular : .medium))
                    .lineLimit(1)
                Text(message.snippet)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                if message.suspicious == true {
                    Label("Looks suspicious", systemImage: "exclamationmark.shield").font(.caption).foregroundStyle(.red)
                }
            }
        }
        .padding(.vertical, 2)
        .animation(.smooth, value: message.flagged)
    }

    static func when(_ d: Date) -> String {
        let cal = Calendar.current
        if cal.isDateInToday(d) { return d.formatted(date: .omitted, time: .shortened) }
        if cal.isDateInYesterday(d) { return "Yesterday" }
        if let days = cal.dateComponents([.day], from: d, to: .now).day, days < 7 {
            return d.formatted(.dateTime.weekday(.wide))
        }
        return d.formatted(date: .numeric, time: .omitted)
    }
}
