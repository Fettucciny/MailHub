import QuickLook
import SafariServices
import SwiftUI
import WebKit

/// A mail with the rest of its conversation: one mail is open, the others are folded above and below it.
struct MessageView: View {
    let id: Int
    let summary: MessageSummary?
    @EnvironmentObject var model: AppModel
    @AppStorage("threads") private var threads = true
    @State private var shown: Int?
    @State private var conversation: [MessageSummary] = []

    var body: some View {
        let open = shown ?? id
        MessagePane(id: open, summary: conversation.first { $0.id == open } ?? (open == id ? summary : nil),
                    covers: summary?.covers ?? [id], conversation: conversation) { next in
            if conversation.first(where: { $0.id == next })?.seen == false { model.markRead([next]) }
            if let i = conversation.firstIndex(where: { $0.id == next }) { conversation[i].seen = true }
            withAnimation(.smooth) { shown = next }
        } removed: { gone in
            conversation.removeAll { $0.id == gone }
            guard let next = conversation.last else { return false }
            withAnimation(.smooth) { shown = next.id }
            return true
        }
        .id(open)
        .task {
            // fetched before the mails are marked read, so the new ones still show it; opening always marks them,
            // also when this is left before the answer comes
            var page: ConversationPage?
            if threads { page = try? await API.get("api/messages/\(id)/thread", as: ConversationPage.self) }
            if summary?.seen != true { model.markRead(summary?.covers ?? [id]) }
            if let page, page.messages.count > 1 { withAnimation(.smooth) { conversation = page.messages } }
        }
    }
}

/// One message: header, the body exactly as the server renders it (its own sanitised HTML page, in a web view),
/// attachments, and a bottom bar of actions.
struct MessagePane: View {
    let id: Int
    let summary: MessageSummary?
    /// The mails Archive, Delete and Junk move: the whole conversation of the list's row.
    let covers: [Int]
    let conversation: [MessageSummary]
    let show: (Int) -> Void
    /// One mail of the conversation was deleted; false when none is left to show.
    let removed: (Int) -> Bool
    @EnvironmentObject var store: MailStore
    @State private var allOlder = false
    @State private var askUnsubscribe = false
    @State private var unsubscribed: String?
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var detail: MessageDetail?
    @State private var error: String?
    @State private var bodyHeight: CGFloat = 120
    @State private var bodyReady = false
    @State private var preview: URL?
    @State private var showDetails = false
    @State private var working = false
    @State private var linksOn = false
    @State private var askLinks = false

    /// Suspicious mail is shown with its links disabled until the user turns them on (as on the web).
    private var suspicious: Bool { detail?.suspicious ?? summary?.suspicious ?? false }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text(detail?.subject ?? summary?.subject ?? "")
                    .font(.title3.bold())
                    .textSelection(.enabled)
                    .padding(.horizontal)
                folded(older, collapsed: older.count > 4 && !allOlder)
                header
                if let error { Text(error).font(.footnote).foregroundStyle(.red).padding(.horizontal) }
                ForEach(detail?.eventChanges ?? []) { c in
                    EventChangeCard(change: c) { withAnimation(.smooth) { detail?.eventChanges?.removeAll { $0.id == c.id } } }
                }
                if detail?.hasInvite == true { InviteCard(messageId: id) }
                if detail?.suspicious == true {
                    VStack(alignment: .leading, spacing: 6) {
                        Label("Careful: this message looks like phishing or a scam", systemImage: "exclamationmark.shield.fill")
                            .bold().foregroundStyle(.red)
                        ForEach(detail?.riskReasons ?? [], id: \.self) { Text("• " + $0).font(.footnote).foregroundStyle(.red) }
                        Text(linksOn ? "Links are enabled. Don't enter passwords or personal details unless you're sure it's genuine."
                                     : "Its links are disabled. Don't open attachments or reply with personal details unless you're sure.")
                            .font(.footnote).foregroundStyle(.secondary)
                        HStack(spacing: 8) {
                            if !linksOn {
                                Button { askLinks = true } label: { Label("Enable links", systemImage: "link") }
                            }
                            if detail?.folderSpecial != "junk" {
                                Button { Task { await act("spam", leave: true) } } label: { Label("Move to Junk", systemImage: "xmark.bin") }
                            }
                        }
                        .buttonStyle(.bordered)
                        .font(.footnote)
                        .padding(.top, 2)
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(.red.opacity(0.08), in: .rect(cornerRadius: 12))
                    .padding(.horizontal)
                }
                if let atts = detail?.attachments, !atts.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            ForEach(atts, id: \.index) { a in
                                Button { Task { await open(a) } } label: {
                                    Label(a.name ?? "Attachment", systemImage: "doc")
                                        .lineLimit(1)
                                        .padding(.horizontal, 12).padding(.vertical, 8)
                                        .glassEffect(.regular.interactive(), in: .capsule)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .padding(.horizontal)
                    }
                    .transition(.opacity)
                }
                Divider().padding(.horizontal)
                MailBody(messageId: id, links: !suspicious || linksOn, height: $bodyHeight, ready: $bodyReady)
                    .id(!suspicious || linksOn)   // a fresh web view when links turn on: the server renders them then
                    .frame(height: bodyHeight)
                    .padding(12)
                    .background(Color.white, in: .rect(cornerRadius: 18))
                    .padding(.horizontal, 10)
                    .opacity(bodyReady ? 1 : 0)
                    .overlay(alignment: .top) { if !bodyReady { ProgressView().padding(.top, 30) } }
                    .animation(.smooth(duration: 0.3), value: bodyReady)
                folded(newer, collapsed: false)
            }
            .padding(.vertical)
        }
        .silkBackground()
        .navigationBarTitleDisplayMode(.inline)
        // An open mail has its own bottom toolbar: the tab bar goes away while it's shown (as in Apple Mail), or the
        // floating tab bar covers Archive, Delete, More and Reply. On the iPhone Duo's inner screen these buttons go
        // into the bar below the camera instead.
        .toolbar(.hidden, for: .tabBar)
        .toolbar {
            ToolbarItemGroup(placement: .bottomBar) {
                Button { Task { await act("archive", leave: true, all: true) } } label: { Label("Archive", systemImage: "archivebox") }
                Button { Task { await act("delete", leave: true, all: true) } } label: { Label("Delete", systemImage: "trash") }
                Button { Task { await toggleFlag() } } label: {
                    Label(detail?.flagged == true ? "Unflag" : "Flag", systemImage: detail?.flagged == true ? "flag.fill" : "flag")
                        .contentTransition(.symbolEffect(.replace))
                }
                Menu {
                    Button { Task { await act("unread", leave: true) } } label: { Label("Mark as unread", systemImage: "envelope.badge") }
                    if conversation.count > 1 {
                        Button(role: .destructive) { Task { await deleteThis() } } label: { Label("Delete only this message", systemImage: "trash") }
                    }
                    Button { Task { await act(detail?.folderSpecial == "junk" ? "notspam" : "spam", leave: true, all: true) } } label: {
                        detail?.folderSpecial == "junk" ? Label("Not junk", systemImage: "tray.and.arrow.up")
                                                        : Label("Move to Junk", systemImage: "xmark.bin")
                    }
                } label: { Label("More", systemImage: "ellipsis.circle") }
                Spacer()
                Menu {
                    Button { model.compose = .reply(id, all: false) } label: { Label("Reply", systemImage: "arrowshape.turn.up.left") }
                    Button { model.compose = .reply(id, all: true) } label: { Label("Reply all", systemImage: "arrowshape.turn.up.left.2") }
                    Button { model.compose = .forward(id) } label: { Label("Forward", systemImage: "arrowshape.turn.up.right") }
                } label: {
                    Label("Reply", systemImage: "arrowshape.turn.up.left")
                } primaryAction: {
                    model.compose = .reply(id, all: false)
                }
            }
        }
        .confirmationDialog(unsubscribeQuestion, isPresented: $askUnsubscribe, titleVisibility: .visible) {
            Button(detail?.unsubscribe?.how == "link" ? "Open the page" : "Unsubscribe", role: .destructive) { Task { await unsubscribe() } }
        }
        .confirmationDialog("Enable the links in this message?", isPresented: $askLinks, titleVisibility: .visible) {
            Button("Enable links", role: .destructive) { withAnimation(.smooth) { linksOn = true } }
        } message: {
            Text("Only do this if you're sure it's genuine.")
        }
        .quickLookPreview($preview)
        .disabled(working)
        .task { await load() }
    }

    @ViewBuilder private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 10) {
                Avatar(name: detail?.sender ?? summary?.sender ?? "")
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text(detail?.sender ?? summary?.sender ?? "").font(.headline).lineLimit(1)
                        Spacer()
                        if let d = detail?.date ?? summary?.date {
                            Text(Date(timeIntervalSince1970: d).formatted(date: .abbreviated, time: .shortened))
                                .font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    Button {
                        withAnimation(.smooth) { showDetails.toggle() }
                    } label: {
                        HStack(spacing: 4) {
                            Text(showDetails ? (detail?.from ?? "") : "to " + (detail?.to.map(\.display).joined(separator: ", ") ?? ""))
                                .lineLimit(showDetails ? nil : 1)
                            Image(systemName: "chevron.down").rotationEffect(.degrees(showDetails ? 180 : 0))
                        }
                        .font(.footnote).foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                    if let u = detail?.unsubscribe {
                        if let done = unsubscribed ?? u.done.map({ "Unsubscribed " + Date(timeIntervalSince1970: $0).formatted(date: .abbreviated, time: .omitted) }) {
                            Text(done).font(.footnote).foregroundStyle(.secondary)
                        } else {
                            Button("Unsubscribe") { askUnsubscribe = true }.font(.footnote).buttonStyle(.plain).foregroundStyle(Theme.gold)
                        }
                    }
                    if showDetails, let d = detail {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("To: " + d.to.map { "\($0.display) <\($0.email)>" }.joined(separator: ", "))
                            if let cc = d.cc, !cc.isEmpty { Text("Cc: " + cc.map(\.email).joined(separator: ", ")) }
                            if let acc = d.accountEmail { Text("Account: \(acc) · \(d.folderName ?? "")") }
                        }
                        .font(.footnote).foregroundStyle(.secondary)
                        .textSelection(.enabled)
                        .transition(.opacity.combined(with: .move(edge: .top)))
                    }
                }
            }
        }
        .padding(.horizontal)
    }

    private func load() async {
        do {
            let d = try await API.get("api/messages/\(id)", as: MessageDetail.self)
            withAnimation(.smooth) { detail = d }
        } catch {
            if Task.isCancelled { return }
            self.error = error.localizedDescription
        }
    }

    // ------------------------------------------------------------ the rest of the conversation
    private var place: Int? { conversation.firstIndex { $0.id == id } }
    private var older: [MessageSummary] { place.map { Array(conversation[..<$0]) } ?? [] }
    private var newer: [MessageSummary] { place.map { Array(conversation[($0 + 1)...]) } ?? [] }

    @ViewBuilder private func folded(_ list: [MessageSummary], collapsed: Bool) -> some View {
        if !list.isEmpty {
            VStack(spacing: 4) {
                if collapsed {
                    Button("\(list.count - 2) earlier messages") { withAnimation(.smooth) { allOlder = true } }
                        .font(.footnote).padding(.vertical, 6)
                }
                ForEach(collapsed ? Array(list.suffix(2)) : list) { m in
                    Button { show(m.id) } label: { ConversationRow(message: m) }.buttonStyle(.plain)
                }
            }
            .padding(.horizontal)
        }
    }

    private func deleteThis() async {
        working = true
        defer { working = false }
        do {
            try await API.send("POST", "api/actions", ["action": "delete", "ids": [id]])
            model.mailChanged()
            if !removed(id) { dismiss() }
        } catch {
            self.error = error.localizedDescription
        }
    }

    // ------------------------------------------------------------ leaving a mailing list
    private var unsubscribeQuestion: String {
        let who = detail?.sender ?? "this list"
        if detail?.unsubscribe?.how == "link" {
            return "Unsubscribe from \(who)? This list only has a web page for it: \(detail?.unsubscribe?.url.flatMap { URL(string: $0)?.host } ?? "")"
        }
        return "Unsubscribe from \(who)? MailHub asks the list to take \(detail?.accountEmail ?? "you") off."
    }

    private func unsubscribe() async {
        if let u = detail?.unsubscribe, u.how == "link" {
            if let s = u.url, let url = URL(string: s) { _ = await UIApplication.shared.open(url) }
            return
        }
        unsubscribed = "Unsubscribing…"
        do {
            try await API.send("POST", "api/messages/\(id)/unsubscribe")
            unsubscribed = "Unsubscribed. The list can take a few days."
        } catch {
            unsubscribed = nil
            self.error = error.localizedDescription
        }
    }

    private func act(_ action: String, leave: Bool, all: Bool = false) async {
        working = true
        defer { working = false }
        do {
            try await API.send("POST", "api/actions", ["action": action, "ids": all ? covers : [id]])
            model.mailChanged()
            if leave { dismiss() }
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func toggleFlag() async {
        guard let on = detail.map({ !$0.flagged }) else { return }
        withAnimation(.smooth) { detail?.flagged = on }
        if (try? await API.send("POST", "api/actions", ["action": on ? "flag" : "unflag", "ids": [id]])) == nil {
            withAnimation(.smooth) { detail?.flagged = !on }
        } else {
            model.mailChanged()
        }
    }

    private func open(_ a: Attachment) async {
        do {
            let data = try await API.request("GET", "api/messages/\(id)/att/\(a.index)")
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("att-\(id)-\(a.index)")
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let name = (a.name ?? "attachment").replacingOccurrences(of: "/", with: "_")
            let url = dir.appendingPathComponent(name)
            try data.write(to: url)
            preview = url
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct Avatar: View {
    let name: String
    var body: some View {
        let initial = name.trimmingCharacters(in: .whitespaces).first.map { String($0).uppercased() } ?? "?"
        let hue = Double(name.unicodeScalars.reduce(0) { ($0 * 31 &+ Int($1.value)) % 360 }) / 360
        Text(initial)
            .font(.headline)
            .foregroundStyle(.white)
            .frame(width: 38, height: 38)
            .background(Circle().fill(Color(hue: hue, saturation: 0.45, brightness: 0.75).gradient))
    }
}

/// The server's rendering of the body (`/api/messages/{id}/body`), sized to its content; links open in Safari.
struct MailBody: UIViewRepresentable {
    let messageId: Int
    var links = true
    @Binding var height: CGFloat
    @Binding var ready: Bool

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.defaultWebpagePreferences.allowsContentJavaScript = false
        // With links off (suspicious mail), web addresses in the text mustn't become tappable either.
        config.dataDetectorTypes = links ? [.link, .phoneNumber, .address, .calendarEvent] : [.phoneNumber, .address, .calendarEvent]
        let web = MailWebView(frame: .zero, configuration: config)
        web.overrideUserInterfaceStyle = .light   // mail is drawn as its sender designed it, on white
        web.isOpaque = false
        web.backgroundColor = .clear
        web.scrollView.isScrollEnabled = false
        web.scrollView.bounces = false
        web.navigationDelegate = context.coordinator
        context.coordinator.observe(web)
        if let url = API.url("api/messages/\(messageId)/body" + (links ? "?links=1" : "")) {
            Task { @MainActor in
                await API.installCookie()
                web.load(URLRequest(url: url))
            }
        }
        return web
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKNavigationDelegate {
        let parent: MailBody
        private var watch: NSKeyValueObservation?

        init(_ parent: MailBody) { self.parent = parent }

        func observe(_ web: WKWebView) {
            watch = web.scrollView.observe(\.contentSize, options: [.new]) { [weak self] sv, _ in
                let h = sv.contentSize.height
                Task { @MainActor in
                    guard let self, h > 0, abs(self.parent.height - h) > 1 else { return }
                    self.parent.height = h
                }
            }
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            (webView as? MailWebView)?.yieldToBackSwipe()   // the page made its gesture recognizers by now
            Task { @MainActor in self.parent.ready = true }
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
            guard action.navigationType == .linkActivated, let url = action.request.url else { return .allow }
            await MainActor.run {
                if ["http", "https"].contains(url.scheme ?? "") {
                    let vc = SFSafariViewController(url: url)
                    UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow }.first?
                        .rootViewController?.topMost.present(vc, animated: true)
                } else {
                    UIApplication.shared.open(url)
                }
            }
            return .cancel
        }
    }
}

extension UIViewController {
    var topMost: UIViewController { presentedViewController?.topMost ?? self }
}

/// The mail's web view, which lets the system's swipe from the left edge (back to the list, with Apple's own
/// animation) go first. Without this the web view's own gestures (text selection, link presses) can catch a swipe
/// that starts over the mail, and the page doesn't go back.
final class MailWebView: WKWebView {
    override func didMoveToWindow() {
        super.didMoveToWindow()
        yieldToBackSwipe()
    }

    func yieldToBackSwipe() {
        guard window != nil, let edge = navigationController?.interactivePopGestureRecognizer else { return }
        edge.isEnabled = true
        var views: [UIView] = [self]
        while let v = views.popLast() {
            for g in v.gestureRecognizers ?? [] where g !== edge { g.require(toFail: edge) }
            views += v.subviews
        }
    }

    private var navigationController: UINavigationController? {
        var r: UIResponder? = self
        while let next = r?.next {
            if let nav = next as? UINavigationController { return nav }
            if let vc = next as? UIViewController, let nav = vc.navigationController { return nav }
            r = next
        }
        return nil
    }
}
