import SwiftUI

/// First screen: which server, then the MailHub username and password. Only the session token is kept.
struct SignInView: View {
    @EnvironmentObject var model: AppModel
    @State private var choice = 0
    @State private var custom = ""
    @State private var username = ""
    @State private var password = ""
    @State private var busy = false
    @State private var error: String?
    @FocusState private var focus: Field?

    private enum Field { case custom, username, password }

    /// The public address comes from the build (repository secret), so it isn't in the public source.
    static let publicServer: String? = {
        let s = (Bundle.main.object(forInfoDictionaryKey: "MailHubPublicURL") as? String ?? "").trimmingCharacters(in: .whitespaces)
        return s.hasPrefix("https://") ? s : nil
    }()

    private let options: [(String, String)] = {
        var list: [(String, String)] = []
        if let pub = SignInView.publicServer { list.append(("Anywhere (\(URL(string: pub)?.host ?? pub))", pub)) }
        list.append(("Home network only (192.168.50.10)", "http://192.168.50.10:8793"))
        list.append(("Other address", ""))
        return list
    }()
    private var other: Int { options.count - 1 }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(spacing: 10) {
                        Image(systemName: "envelope.badge.shield.half.filled")
                            .font(.system(size: 54, weight: .regular))
                            .foregroundStyle(.tint)
                            .symbolEffect(.bounce, value: busy)
                        Text("MailHub").font(.largeTitle.bold())
                        Text("Your household mail").foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
                    .listRowBackground(Color.clear)
                }
                .silkRows()
                Section("Server") {
                    Picker("Server", selection: $choice.animation(.smooth)) {
                        ForEach(options.indices, id: \.self) { i in Text(options[i].0).tag(i) }
                    }
                    .pickerStyle(.inline)
                    .labelsHidden()
                    if choice == other {
                        TextField("https://…", text: $custom)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .focused($focus, equals: .custom)
                            .transition(.move(edge: .top).combined(with: .opacity))
                    }
                }
                .silkRows()
                Section("Sign in") {
                    TextField("Username", text: $username)
                        .textContentType(.username)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($focus, equals: .username)
                        .submitLabel(.next)
                        .onSubmit { focus = .password }
                    SecureField("Password", text: $password)
                        .textContentType(.password)
                        .focused($focus, equals: .password)
                        .submitLabel(.go)
                        .onSubmit { Task { await signIn() } }
                }
                .silkRows()
                Section {
                    Button {
                        Task { await signIn() }
                    } label: {
                        HStack {
                            Spacer()
                            if busy { ProgressView().padding(.trailing, 6) }
                            Text(busy ? "Signing in…" : "Sign in").bold()
                            Spacer()
                        }
                    }
                    .disabled(busy || username.isEmpty || password.isEmpty)
                    if let error {
                        Text(error).foregroundStyle(.red).font(.footnote)
                            .transition(.opacity)
                    }
                }
                .silkRows()
            }
            .silkBackground()
            .animation(.smooth, value: error)
            .navigationBarTitleDisplayMode(.inline)
            .onAppear {
                if let s = SharedStore.server?.absoluteString {
                    if let i = options.firstIndex(where: { $0.1 == s }) { choice = i } else { choice = other; custom = s }
                }
            }
        }
    }

    private func signIn() async {
        let text = choice == other ? custom.trimmingCharacters(in: .whitespaces) : options[choice].1
        guard let url = URL(string: text), url.scheme == "https" || url.scheme == "http", url.host != nil else {
            error = "Enter an address starting with https://"
            return
        }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let token = try await API.login(server: url, username: username.trimmingCharacters(in: .whitespaces),
                                            password: password)
            password = ""
            await model.signIn(server: url, token: token)
        } catch {
            self.error = (error as? APIError)?.message ?? "Can't reach \(text): \(error.localizedDescription)"
        }
    }
}
