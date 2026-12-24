import SwiftUI
import UserNotifications
import WebKit

/// Settings made for the phone. What only makes sense on a big screen (adding an account with its sign-in
/// flow, connecting a calendar, admin pages) opens the web settings page in a sheet.
struct SettingsView: View {
    @AppStorage("threads") private var threads = true
    @EnvironmentObject var model: AppModel
    @State private var accounts: [Account] = []
    @State private var spamMode = "auto"
    @State private var calendar: CalendarSettings?
    @State private var display = ""
    @State private var notifications: UNAuthorizationStatus = .notDetermined
    @State private var web: WebPage?
    @State private var changingPassword = false
    @State private var confirmSignOut = false
    @State private var error: String?

    struct WebPage: Identifiable { let hash: String; var id: String { hash } }
    private struct SpamInfo: Decodable { let mode: String? }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    HStack(spacing: 14) {
                        Avatar(name: display.isEmpty ? (model.user?.username ?? "") : display)
                            .scaleEffect(1.3).frame(width: 50, height: 50)
                        VStack(alignment: .leading, spacing: 2) {
                            TextField("Your name", text: $display)
                                .font(.headline)
                                .onSubmit { Task { try? await API.send("PATCH", "api/me", ["display": display]) } }
                            Text(model.user?.username ?? "").font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, 4)
                    Button { changingPassword = true } label: { Label("Change password", systemImage: "key") }
                }
                .silkRows()

                Section {
                    ForEach(accounts) { a in
                        NavigationLink {
                            SignatureEditor(account: a) { html in
                                if let i = accounts.firstIndex(where: { $0.id == a.id }) { accounts[i].signature = html }
                            }
                        } label: {
                        HStack(spacing: 12) {
                            ProviderIcon(provider: a.provider, size: 28)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(a.email).lineLimit(1)
                                Text(a.status == "error" ? (a.error ?? "Problem") : (a.label ?? ""))
                                    .font(.caption)
                                    .foregroundStyle(a.status == "error" ? .orange : .secondary)
                                    .lineLimit(2)
                            }
                            Spacer()
                            Circle().fill(a.status == "error" ? Color.orange : .green).frame(width: 8, height: 8)
                        }
                        }
                    }
                    Button { web = WebPage(hash: "settings=accounts") } label: {
                        Label("Add or manage accounts", systemImage: "plus.circle")
                    }
                } header: {
                    Text("Mail accounts")
                } footer: {
                    Text("Tap an account for its signature.")
                }
                .silkRows()

                Section {
                    Picker(selection: $spamMode) {
                        Text("Automatic").tag("auto")
                        Text("Trial (compare only)").tag("trial")
                        Text("Off").tag("off")
                    } label: {
                        Label("Spam filter", systemImage: "shield.lefthalf.filled")
                    }
                    .onChange(of: spamMode) { old, new in
                        guard old != new else { return }
                        Task { try? await API.send("PATCH", "api/me", ["spam_mode": new]) }
                    }
                    Button { withAnimation(.smooth) { model.tab = .screening } } label: {
                        Label("Review decisions", systemImage: "checkmark.shield")
                    }
                } header: {
                    Text("Spam")
                } footer: {
                    Text(spamMode == "auto" ? "MailHub moves spam to Junk and rescues wanted mail from it."
                         : spamMode == "trial" ? "MailHub only notes what it would do, to compare with your provider."
                         : "MailHub leaves your mail where your provider put it.")
                }
                .silkRows()

                Section("Calendar") {
                    if let c = calendar, c.connected {
                        LabeledContent {
                            Text(c.calendar ?? "")
                        } label: {
                            Label(c.username ?? "Connected", systemImage: "calendar")
                        }
                        Toggle(isOn: Binding(get: { calendar?.auto ?? true }, set: { on in
                            calendar = CalendarSettings(connected: c.connected, username: c.username, calendar: c.calendar, auto: on)
                            Task { try? await API.send("PATCH", "api/calendar", ["auto": on]) }
                        })) {
                            Label("Add events from mail", systemImage: "sparkles")
                        }
                    }
                    Button { web = WebPage(hash: "settings=calendar") } label: {
                        Label(calendar?.connected == true ? "Calendar settings" : "Connect a calendar",
                              systemImage: "calendar.badge.plus")
                    }
                }
                .silkRows()

                Section("This iPhone") {
                    LabeledContent {
                        Text(notificationText).foregroundStyle(notifications == .authorized ? .green : .secondary)
                    } label: {
                        Label("Notifications", systemImage: "bell.badge")
                    }
                    if notifications != .authorized {
                        Button("Turn on in iOS Settings") {
                            if let url = URL(string: UIApplication.openNotificationSettingsURLString) {
                                UIApplication.shared.open(url)
                            }
                        }
                    }
                    Toggle(isOn: $threads) { Label("Group mail into conversations", systemImage: "bubble.left.and.bubble.right") }
                        .tint(Theme.seal)
                    LabeledContent {
                        Text(model.server?.host ?? "").lineLimit(1)
                    } label: {
                        Label("Server", systemImage: "server.rack")
                    }
                }
                .silkRows()

                Section {
                    Button { web = WebPage(hash: "settings=\(model.user?.isAdmin == true ? "accounts" : "profile")") } label: {
                        Label("All settings (web)", systemImage: "safari")
                    }
                    Button(role: .destructive) { confirmSignOut = true } label: {
                        Label("Sign out", systemImage: "rectangle.portrait.and.arrow.right")
                    }
                }
                .silkRows()
                if let error { Section { Text(error).foregroundStyle(.red) }.silkRows() }
            }
            .silkBackground()
            .navigationTitle("Settings")
            .animation(.smooth, value: accounts)
            .animation(.smooth, value: calendar?.connected)
            .refreshable { await load() }
            .task { await load() }
            .sheet(item: $web, onDismiss: { Task { await load(); model.mailChanged() } }) { page in
                NavigationStack {
                    WebSheet(hash: page.hash)
                        .ignoresSafeArea(edges: .bottom)
                        .navigationTitle("Settings")
                        .navigationBarTitleDisplayMode(.inline)
                        .toolbar {
                            ToolbarItem(placement: .confirmationAction) {
                                Button { web = nil } label: { Label("Done", systemImage: "checkmark") }
                            }
                        }
                }
            }
            .sheet(isPresented: $changingPassword) { PasswordSheet() }
            .confirmationDialog("Sign out of MailHub on this iPhone?", isPresented: $confirmSignOut, titleVisibility: .visible) {
                Button("Sign out", role: .destructive) { Task { await model.signOut() } }
            }
        }
    }

    private var notificationText: String {
        switch notifications {
        case .authorized, .provisional, .ephemeral: "On"
        case .denied: "Off"
        default: "Not set"
        }
    }

    private func load() async {
        async let accs = try? API.get("api/accounts", as: [Account].self)
        async let spam = try? API.get("api/spam", as: SpamInfo.self)
        async let cal = try? API.get("api/calendar", as: CalendarSettings.self)
        async let state = try? API.get("api/state", as: ServerState.self)
        let (a, s, c, st) = await (accs, spam, cal, state)
        withAnimation(.smooth) {
            accounts = a ?? accounts
            if let m = s?.mode { spamMode = m }
            calendar = c ?? calendar
            if let u = st?.user {
                model.user = u
                display = u.display ?? ""
            }
        }
        notifications = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
    }
}

struct PasswordSheet: View {
    @Environment(\.dismiss) private var dismiss
    @State private var old = ""
    @State private var new = ""
    @State private var again = ""
    @State private var error: String?
    @State private var saving = false

    var body: some View {
        NavigationStack {
            Form {
                SecureField("Current password", text: $old).textContentType(.password)
                Section {
                    SecureField("New password", text: $new).textContentType(.newPassword)
                    SecureField("New password again", text: $again).textContentType(.newPassword)
                } footer: { Text("At least 8 characters.") }
                .silkRows()
                if let error { Text(error).foregroundStyle(.red) }
            }
            .silkBackground()
            .navigationTitle("Change password")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button { dismiss() } label: { Label("Cancel", systemImage: "xmark") }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button { Task { await save() } } label: { Label("Save", systemImage: "checkmark") }
                        .buttonStyle(.glassProminent)
                        .disabled(saving || old.isEmpty || new.count < 8 || new != again)
                }
            }
        }
    }

    private func save() async {
        saving = true
        defer { saving = false }
        do {
            try await API.send("POST", "api/me/password", ["old": old, "new": new])
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

/// The web GUI's settings page (signed in with the same session cookie).
struct WebSheet: UIViewRepresentable {
    let hash: String

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        let web = WKWebView(frame: .zero, configuration: config)
        if let server = API.server, var c = URLComponents(url: server, resolvingAgainstBaseURL: false) {
            c.path = "/"
            c.fragment = hash
            if let url = c.url {
                Task { @MainActor in
                    await API.installCookie()
                    web.load(URLRequest(url: url))
                }
            }
        }
        return web
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}
}
