// MailHub for iOS: a native window onto the household MailHub server's web GUI.
// Adds what Safari can't: notifications and badge, background checks for new mail,
// opening links in Safari, saving attachments through the share sheet.
import BackgroundTasks
import SwiftUI
import UserNotifications

@main
struct MailHubApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var model = AppModel.shared
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
        }
        .onChange(of: phase) { newPhase in
            if newPhase == .background {
                Refresh.schedule()
            } else if newPhase == .active {
                model.becameActive()
            }
        }
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        BGTaskScheduler.shared.register(forTaskWithIdentifier: Refresh.taskID, using: nil) { task in
            if let task = task as? BGAppRefreshTask {
                Refresh.handle(task)
            } else {
                task.setTaskCompleted(success: false)
            }
        }
        if AppModel.shared.server != nil { Task { @MainActor in Push.start() } }
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        Task { @MainActor in Push.didRegister(deviceToken) }
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        // no push (e.g. a simulator): background refresh still checks now and then
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        // While the app is open, the page already shows new mail (and posts its own notification); a server
        // push arriving at the same moment would be a second banner for the same mail.
        if notification.request.content.userInfo["ids"] != nil {
            completionHandler([.badge])
        } else {
            completionHandler([.banner, .sound, .badge])
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        let ids = (info["ids"] as? [Any])?.compactMap { ($0 as? NSNumber)?.intValue } ?? []
        if let id = (info["message"] as? NSNumber)?.intValue ?? (ids.count == 1 ? ids[0] : nil) {
            DispatchQueue.main.async { AppModel.shared.openMessage(id) }
        }
        completionHandler()
    }
}

final class AppModel: ObservableObject {
    static let shared = AppModel()
    /// The public address (Cloudflare), set at build time from the repository secret MAILHUB_PUBLIC_URL so it
    /// isn't in the public source; nil in a build without it (then only the home network or a typed address).
    static let publicServer: String? = {
        let s = (Bundle.main.object(forInfoDictionaryKey: "MailHubPublicURL") as? String ?? "")
            .trimmingCharacters(in: .whitespaces)
        return s.hasPrefix("https://") ? s : nil
    }()

    @Published var server: URL?
    @Published var choosingServer = false
    /// Set by the web view; used to open a message from a notification.
    weak var webView: AnyObject?
    var pendingMessage: Int?

    init() {
        if let s = UserDefaults.standard.string(forKey: "server"), let u = URL(string: s) {
            server = u
        }
        choosingServer = server == nil
    }

    func use(server url: URL) {
        UserDefaults.standard.set(url.absoluteString, forKey: "server")
        server = url
        choosingServer = false
        Task { @MainActor in
            Push.start()
            await Push.sync()
        }
    }

    func openMessage(_ id: Int) {
        pendingMessage = id
        NotificationCenter.default.post(name: .mailHubOpenMessage, object: id)
    }

    func becameActive() {
        NotificationCenter.default.post(name: .mailHubBecameActive, object: nil)
        if server != nil { Task { @MainActor in await Push.sync() } }
    }
}

extension Notification.Name {
    static let mailHubOpenMessage = Notification.Name("mailHubOpenMessage")
    static let mailHubBecameActive = Notification.Name("mailHubBecameActive")
}

struct RootView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        if model.choosingServer || model.server == nil {
            ConnectView()
        } else if let server = model.server {
            WebContainer(server: server)
                .ignoresSafeArea(.container, edges: .bottom)
        }
    }
}

struct ConnectView: View {
    @EnvironmentObject var model: AppModel
    @State private var choice = 0
    @State private var custom = ""
    @State private var busy = false
    @State private var error: String?

    private let options: [(String, String)] = {
        var list: [(String, String)] = []
        if let pub = AppModel.publicServer {
            list.append(("Anywhere (\(URL(string: pub)?.host ?? pub))", pub))
        }
        list.append(("Home network only (192.168.50.10)", "http://192.168.50.10:8793"))
        list.append(("Other address", ""))
        return list
    }()
    private var other: Int { options.count - 1 }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Server", selection: $choice) {
                        ForEach(options.indices, id: \.self) { i in Text(options[i].0).tag(i) }
                    }
                    .pickerStyle(.inline)
                    .labelsHidden()
                    if choice == other {
                        TextField("https://…", text: $custom)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                    }
                } header: {
                    Text("Which MailHub server should this app use?")
                }
                Section {
                    Button(busy ? "Connecting…" : "Connect") { connect() }
                        .disabled(busy)
                    if let error { Text(error).foregroundStyle(.red).font(.footnote) }
                }
            }
            .navigationTitle("MailHub")
            .onAppear {
                if let s = model.server?.absoluteString {
                    if let i = options.firstIndex(where: { $0.1 == s }) { choice = i } else { choice = other; custom = s }
                }
            }
        }
    }

    private func connect() {
        let text = choice == other ? custom.trimmingCharacters(in: .whitespaces) : options[choice].1
        guard let url = URL(string: text), url.scheme == "https" || url.scheme == "http", url.host != nil else {
            error = "Enter an address starting with https://"
            return
        }
        busy = true
        error = nil
        var req = URLRequest(url: url.appendingPathComponent("api/health"))
        req.timeoutInterval = 8
        URLSession.shared.dataTask(with: req) { _, response, err in
            DispatchQueue.main.async {
                busy = false
                if let http = response as? HTTPURLResponse, http.statusCode < 500 {
                    model.use(server: url)
                } else {
                    error = "Can't reach \(text). \(err?.localizedDescription ?? "")"
                }
            }
        }.resume()
    }
}
