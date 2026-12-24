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
    @Published var drafts: [DraftSummary] = []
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

    func loadDrafts() async {
        guard let r = try? await API.get("api/drafts", as: DraftList.self) else { return }
        withAnimation(.smooth) { drafts = r.drafts }
    }

    var unreadInboxes: Int { accounts.compactMap(\.inbox).reduce(0) { $0 + $1.unread } }
    func account(_ id: Int) -> Account? { accounts.first { $0.id == id } }
}

/// The Mail tab: the chosen mailbox's messages (All inboxes at first), and a sidebar to choose another.
struct MailRoot: View {
    @EnvironmentObject var model: AppModel
    @StateObject private var store = MailStore()
    // Kept in the model: folding or unfolding the iPhone Duo rebuilds the tabs, and this keeps your mailbox and open mail.
    private var current: Mailbox { get { model.mailbox } nonmutating set { model.mailbox = newValue } }
    private var path: NavigationPath { get { model.mailPath } nonmutating set { model.mailPath = newValue } }
    @State private var sidebar = false

    var body: some View {
        NavigationStack(path: $model.mailPath) {
            Group {
                if current == .drafts {
                    DraftsList(onMenu: { withAnimation(.spring(duration: 0.35)) { sidebar = true } })
                } else {
                    MessageList(mailbox: current, onMenu: { withAnimation(.spring(duration: 0.35)) { sidebar = true } })
                        .id(current.query)
                }
            }
                .navigationDestination(for: MessageSummary.self) { MessageView(id: $0.id, summary: $0) }
                .navigationDestination(for: Int.self) { MessageView(id: $0, summary: nil) }
                // The tab bar shows only on the list itself: not with the sidebar out, and not at all while a mail is
                // open (the list stays under it in the stack, so it must ask for hidden too, or its "visible" wins
                // when the open mail is scrolled to the top). It comes back once you're back on the list.
                .toolbar(sidebar || !path.isEmpty ? .hidden : .visible, for: .tabBar)
        }
        .overlay(alignment: .leading) {
            // swipe in from the left edge to open the sidebar (only on the list, so the back swipe still works)
            if path.isEmpty && !sidebar {
                Color.clear.frame(width: 18).contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 12).onEnded { g in
                        if g.translation.width > 40 { withAnimation(.spring(duration: 0.35)) { sidebar = true } }
                    })
            }
        }
        .overlay {
            if sidebar {
                Color.black.opacity(0.4).ignoresSafeArea()
                    .onTapGesture { close() }
                    .transition(.opacity)
            }
        }
        .overlay(alignment: .leading) {
            if sidebar {
                MailSidebar(current: current) { m in
                    current = m
                    close()
                }
                .containerRelativeFrame(.horizontal) { w, _ in min(330, w * 0.84) }
                .frame(maxHeight: .infinity)
                .background(Theme.silk.ignoresSafeArea())
                .overlay(alignment: .trailing) { Rectangle().fill(.white.opacity(0.12)).frame(width: 0.5).ignoresSafeArea() }
                .shadow(color: .black.opacity(0.5), radius: 20)
                .gesture(DragGesture(minimumDistance: 12).onEnded { g in if g.translation.width < -40 { close() } })
                .transition(.move(edge: .leading))
            }
        }
        .environmentObject(store)
        .task { await store.load() }
        .task(id: model.draftsVersion) { await store.loadDrafts() }
        .onChange(of: model.mailVersion) { Task { await store.load() } }
        .onChange(of: model.openMessage) { _, id in
            guard let id else { return }
            model.openMessage = nil
            sidebar = false
            current = .allInboxes
            var p = NavigationPath()
            p.append(id)
            path = p
        }
    }

    private func close() { withAnimation(.spring(duration: 0.35)) { sidebar = false } }
}

// ------------------------------------------------------------------ sidebar
/// Every mailbox: All inboxes (drops down to each account's inbox), Unread, Flagged, and each account
/// (drops down to its folders). Drop-downs start closed.
struct MailSidebar: View {
    @EnvironmentObject var store: MailStore
    let current: Mailbox
    let pick: (Mailbox) -> Void
    @State private var inboxesOpen = false
    @State private var open: Set<Int> = []

    var body: some View {
        List {
            Section {
                HStack(spacing: 0) {
                    row(.allInboxes, count: store.unreadInboxes) {
                        Image(systemName: "tray.2.fill").foregroundStyle(Theme.seal)
                    }
                    chevron(inboxesOpen) { inboxesOpen.toggle() }
                }
                .listRowBackground(current.query == Mailbox.allInboxes.query ? Theme.rowStrong : Theme.row)
                if inboxesOpen {
                    ForEach(store.accounts) { a in
                        if let inbox = a.inbox {
                            let m = Mailbox.folder(inbox, a)
                            row(m, count: inbox.unread) { ProviderIcon(provider: a.provider, size: 22) }
                                .padding(.leading, 18)
                                .listRowBackground(current.query == m.query ? Theme.rowStrong : Theme.row)
                        }
                    }
                }
                ForEach([Mailbox.combined("unread", "Unread"), .combined("flagged", "Flagged")], id: \.query) { m in
                    row(m, count: 0) {
                        Image(systemName: m.query == "unread" ? "envelope.badge.fill" : "flag.fill")
                            .foregroundStyle(m.query == "unread" ? Theme.seal : Theme.gold)
                    }
                    .listRowBackground(current.query == m.query ? Theme.rowStrong : Theme.row)
                }
                if !store.drafts.isEmpty || current == .drafts {
                    row(.drafts, count: store.drafts.count) { Image(systemName: "doc.fill").foregroundStyle(Theme.gold) }
                        .listRowBackground(current == .drafts ? Theme.rowStrong : Theme.row)
                }
            }
            Section("Accounts") {
                ForEach(store.accounts) { a in
                    Button { toggle(a.id) } label: {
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
                            Spacer()
                            Image(systemName: "chevron.right")
                                .font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                                .rotationEffect(.degrees(open.contains(a.id) ? 90 : 0))
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .listRowBackground(Theme.row)
                    if open.contains(a.id) {
                        ForEach(a.folders ?? []) { f in
                            let m = Mailbox.folder(f, a)
                            row(m, title: f.name, count: f.special == "junk" || f.special == "trash" ? 0 : f.unread) {
                                Image(systemName: Self.symbol(f.special)).foregroundStyle(.secondary)
                            }
                            .padding(.leading, 18)
                            .listRowBackground(current.query == m.query ? Theme.rowStrong : Theme.row)
                        }
                    }
                }
            }
            if let e = store.error {
                Section { Label(e, systemImage: "wifi.exclamationmark").foregroundStyle(.secondary) }.silkRows()
            }
        }
        .scrollContentBackground(.hidden)
        .safeAreaInset(edge: .top) {
            Text("Mailboxes").font(.largeTitle.bold())
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 20).padding(.top, 8)
        }
        .refreshable { await store.load() }
        .animation(.smooth, value: store.accounts)
        .animation(.smooth, value: inboxesOpen)
        .animation(.smooth, value: open)
    }

    private func row<Icon: View>(_ m: Mailbox, title: String? = nil, count: Int,
                                 @ViewBuilder icon: () -> Icon) -> some View {
        Button { pick(m) } label: {
            MailboxRow(title: title ?? m.title, count: count, icon: icon).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func chevron(_ isOpen: Bool, _ action: @escaping () -> Void) -> some View {
        Button { withAnimation(.smooth) { action() } } label: {
            Image(systemName: "chevron.right")
                .font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                .rotationEffect(.degrees(isOpen ? 90 : 0))
                .frame(width: 36, height: 30).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func toggle(_ id: Int) {
        withAnimation(.smooth) { if open.contains(id) { open.remove(id) } else { open.insert(id) } }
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
    /// Opens the mailbox sidebar (the button at the top left).
    var onMenu: (() -> Void)? = nil
    @EnvironmentObject var model: AppModel
    @EnvironmentObject var store: MailStore
    @State private var messages: [MessageSummary] = []
    @State private var more = false
    @State private var loading = true
    @State private var error: String?
    @State private var undo: (text: String, token: String)?
    @State private var searchText = ""
    @State private var filters = SearchFilters()
    @State private var filtering = false
    /// One row per conversation (Settings).
    @AppStorage("threads") private var threads = true
    @State private var results: [MessageSummary]?

    private var shown: [MessageSummary] { results ?? messages }
    /// How far (in points, the same on every screen: the iPhone Duo's inner screen is much wider) a swipe must go to read or archive at once.
    static let fullSwipe: CGFloat = 120

    var body: some View {
        List {
            if !filters.isEmpty { chips.listRowBackground(Color.clear) }
            ForEach(shown) { m in
                // Our own swipe row, not `swipeActions`: the system's full swipe can't be made shorter, and the user
                // wanted Read and Archive to take a shorter swipe (`fullSwipe`).
                SwipeRow(leading: SwipeAction(label: m.seen ? "Unread" : "Read", icon: m.seen ? "envelope.badge" : "envelope.open",
                                              color: .blue) { Task { await setSeen(m, !m.seen) } },
                         trailing: SwipeAction(label: "Archive", icon: "archivebox", color: .green) { Task { await archive(m) } },
                         fullDistance: Self.fullSwipe,
                         onTap: { model.mailPath.append(m) }) {
                    MessageRow(message: m, account: mailbox.isCombined ? store.account(m.accountId) : nil)
                        .padding(.horizontal, 16).padding(.vertical, 9)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .contextMenu {
                    Button { Task { await setSeen(m, !m.seen) } } label: {
                        Label(m.seen ? "Mark as unread" : "Mark as read", systemImage: m.seen ? "envelope.badge" : "envelope.open")
                    }
                    Button { Task { await flag(m) } } label: {
                        Label(m.flagged ? "Unflag" : "Flag", systemImage: m.flagged ? "flag.slash" : "flag")
                    }
                    Button { Task { await archive(m) } } label: { Label("Archive", systemImage: "archivebox") }
                }
                .listRowInsets(EdgeInsets())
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
        .onChange(of: searchText) { _, t in
            guard t.isEmpty else { return }
            if filters.isEmpty { withAnimation(.smooth) { results = nil } } else { Task { await search() } }
        }
        .onChange(of: threads) { Task { await load() } }
        .refreshable {
            async let counts: Void = store.load()
            await load()
            await counts
        }
        .task { await load() }
        .onChange(of: model.mailVersion) { Task { await load() } }
        .toolbar {
            if let onMenu {
                ToolbarItem(placement: .topBarLeading) {
                    Button(action: onMenu) { Label("Mailboxes", systemImage: "sidebar.left") }
                        .accessibilityLabel("Mailboxes")
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button { filtering = true } label: {
                    Label("Search filters", systemImage: filters.isEmpty ? "line.3.horizontal.decrease" : "line.3.horizontal.decrease.circle.fill")
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button { model.compose = .new(accountId: mailbox.accountId) } label: { Label("New message", systemImage: "square.and.pencil") }
            }
        }
        .sheet(isPresented: $filtering) {
            SearchFilterSheet(accounts: store.accounts, filters: filters) { f in
                withAnimation(.smooth) { filters = f }
                Task { await search() }
            }
        }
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

    /// The filters in use, each with a cross to drop it.
    private var chips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                if !filters.from.isEmpty { chip("From \(filters.from)") { $0.from = "" } }
                if let d = filters.after { chip("Since " + d.formatted(date: .abbreviated, time: .omitted)) { $0.after = nil } }
                if let d = filters.before { chip("Before " + d.formatted(date: .abbreviated, time: .omitted)) { $0.before = nil } }
                if let a = filters.account { chip(store.account(a)?.email ?? "Account") { $0.account = nil } }
                if filters.attachment { chip("With attachment") { $0.attachment = false } }
            }
        }
    }

    private func chip(_ text: String, _ drop: @escaping (inout SearchFilters) -> Void) -> some View {
        Button {
            withAnimation(.smooth) { drop(&filters) }
            Task { await search() }
        } label: {
            Label(text, systemImage: "xmark").font(.footnote)
                .padding(.horizontal, 10).padding(.vertical, 6)
                .background(Theme.rowStrong, in: .capsule)
        }
        .buttonStyle(.plain)
    }

    private var listPath: String { "api/messages?folder=\(mailbox.query)&limit=60" + (threads ? "&threads=1" : "") }

    private func load() async {
        do {
            let page = try await API.get(listPath, as: MessagePage.self)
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
            listPath + "&before_date=\(last.date ?? 0)&before_id=\(last.id)",
            as: MessagePage.self) {
            messages += page.messages.filter { n in !messages.contains { $0.id == n.id } }
            more = page.more
        }
    }

    private func search() async {
        let t = searchText.trimmingCharacters(in: .whitespaces)
        guard !t.isEmpty || !filters.isEmpty else {
            withAnimation(.smooth) { results = nil }
            return
        }
        var path = "api/search?q=\(API.q(t))" + filters.query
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
            try await API.send("POST", "api/actions", ["action": seen ? "read" : "unread", "ids": seen ? m.covers : [m.id]])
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
            let r = try await API.post("api/actions", ["action": "archive", "ids": m.covers], as: ActionResult.self)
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
    static let allInboxes = Mailbox.combined("inbox", "All inboxes")
    static let drafts = Mailbox.combined("drafts", "Drafts")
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
                    Text(message.people)
                        .font(.body.weight(message.seen ? .regular : .semibold))
                        .lineLimit(1)
                    if let t = message.thread, t.count > 1 {
                        Text("\(t.count)").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                            .padding(.horizontal, 6).padding(.vertical, 1)
                            .background(Theme.rowStrong, in: .capsule)
                            .fixedSize()
                    }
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
