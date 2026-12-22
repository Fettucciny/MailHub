// MailHub for iPhone: a native SwiftUI app on the household MailHub server's API.
// Tabs: Mail, Calendar, Screening (MailHub's automatic decisions to keep or revert), Settings.
// Pushes come from the server (Push.swift); a notification extension fills in sender and subject on the phone.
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
        .onChange(of: phase) { _, newPhase in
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
        if SharedStore.session != nil { Task { @MainActor in Push.start() } }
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
        // While the app is open the mail list updates live; a banner on top would be noise.
        completionHandler([.badge, .list])
        Task { @MainActor in AppModel.shared.mailChanged() }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        let ids = (info["ids"] as? [Any])?.compactMap { ($0 as? NSNumber)?.intValue } ?? []
        let id = (info["message"] as? NSNumber)?.intValue ?? (ids.count == 1 ? ids[0] : nil)
        Task { @MainActor in AppModel.shared.openFromNotification(id) }
        completionHandler()
    }
}

enum AppTab: Hashable { case mail, calendar, screening, settings }

@MainActor
final class AppModel: ObservableObject {
    static let shared = AppModel()

    @Published var signedIn: Bool
    @Published var tab: AppTab = .mail
    @Published var user: UserInfo?
    /// A message to show (from a notification); the Mail tab opens it.
    @Published var openMessage: Int?
    /// Bumped when mail changed (push, live event); lists reload.
    @Published var mailVersion = 0
    @Published var screeningOpen = 0
    /// The Mail tab's mailbox and open mail: here rather than in the view, so they survive the Duo's fold/unfold.
    @Published var mailbox = Mailbox.allInboxes
    @Published var mailPath = NavigationPath()
    private var listener: UUID?

    var server: URL? { SharedStore.server }

    private init() {
        // the app before 1.0 (2) kept the server in standard defaults: carry it over
        if SharedStore.server == nil, let s = UserDefaults.standard.string(forKey: "server"), let u = URL(string: s) {
            SharedStore.server = u
        }
        signedIn = SharedStore.server != nil && SharedStore.session != nil
        if signedIn { started() }
    }

    func signIn(server: URL, token: String) async {
        SharedStore.server = server
        SharedStore.session = token
        await API.installCookie()
        withAnimation(.smooth) { signedIn = true }
        started()
    }

    func signOut() async {
        try? await API.send("POST", "api/logout")
        await API.clearCookies()
        signedOut()
    }

    func signedOut() {
        LiveEvents.shared.stop()
        SharedStore.session = nil
        SharedStore.defaults.removeObject(forKey: "registered")
        UNUserNotificationCenter.current().setBadgeCount(0)
        mailbox = .allInboxes
        mailPath = NavigationPath()
        withAnimation(.smooth) { signedIn = false }
    }

    private func started() {
        Push.start()
        Task {
            await API.installCookie()
            await Push.sync()
            user = (try? await API.get("api/state", as: ServerState.self))?.user
            await refreshScreeningCount()
        }
        LiveEvents.shared.start()
        if let listener { LiveEvents.shared.remove(listener) }
        listener = LiveEvents.shared.listen { [weak self] ev in
            guard let self else { return }
            switch ev["type"] as? String {
            case "new", "folder", "folders", "spam": self.mailChanged()
            default: break
            }
            if ["spam", "calendar"].contains(ev["type"] as? String ?? "") {
                Task { await self.refreshScreeningCount() }
            }
        }
    }

    func mailChanged() { mailVersion &+= 1 }

    /// Marks an opened message read. A task of its own: leaving the message ends the view's task, and the request with it.
    func markRead(_ id: Int) {
        Task {
            for wait in [0, 2, 10] {
                try? await Task.sleep(for: .seconds(wait))
                do {
                    try await API.send("POST", "api/actions", ["action": "read", "ids": [id]])
                    break
                } catch { continue }
            }
            mailChanged()
        }
    }

    func refreshScreeningCount() async {
        if let list = try? await API.get("api/screening", as: ScreeningList.self) {
            withAnimation(.smooth) { screeningOpen = list.open }
        }
    }

    func becameActive() {
        guard signedIn else { return }
        LiveEvents.shared.start()
        mailChanged()
        Task {
            await Push.sync()
            await refreshScreeningCount()
        }
    }

    func openFromNotification(_ id: Int?) {
        withAnimation(.smooth) { tab = .mail }
        if let id { openMessage = id }
    }
}

struct RootView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Group {
            if model.signedIn {
                MainTabs()
                    .transition(.opacity.combined(with: .scale(scale: 0.98)))
            } else {
                SignInView()
                    .transition(.opacity)
            }
        }
        .animation(.smooth(duration: 0.35), value: model.signedIn)
        .preferredColorScheme(.dark)
        .tint(Theme.seal)
    }
}

/// The tabs, the same TabView on every screen. On the iPhone Duo's inner screen the system (iOS 27.1 SDK) moves the
/// tab bar and every toolbar button into the bar reserved on the right edge below the camera, by itself: so every
/// menu item in this app is a standard toolbar item with an icon and a title (a `Label`), and none is hand-drawn.
/// Unfolding adds a small flourish (`ScreenLayout.swift`): the page opens out a little and a light runs from the crease.
struct MainTabs: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var screen: ScreenKind?
    @State private var unfolds = 0   // counts unfolds, to start the animation

    var body: some View {
        TabView(selection: $model.tab) {
            Tab("Mail", systemImage: "envelope", value: AppTab.mail) {
                MailRoot()
            }
            Tab("Calendar", systemImage: "calendar", value: AppTab.calendar) {
                CalendarRoot()
            }
            Tab("Screening", systemImage: "checkmark.shield", value: AppTab.screening) {
                ScreeningView()
            }
            .badge(model.screeningOpen)
            Tab("Settings", systemImage: "gearshape", value: AppTab.settings) {
                SettingsView()
            }
        }
        .tabBarMinimizeBehavior(.onScrollDown)
        .unfoldEffect(trigger: unfolds, enabled: !reduceMotion)
        .background {
            GeometryReader { geo in
                Color.clear
                    .onAppear { screen = ScreenKind.of(geo.size) }   // at launch: no animation
                    .onChange(of: geo.size) { _, size in
                        let kind = ScreenKind.of(size)
                        guard kind != screen else { return }
                        if kind == .foldInner && screen != nil { unfolds += 1 }
                        screen = kind
                    }
            }
        }
    }
}
