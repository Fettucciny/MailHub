import UIKit
import UserNotifications
import WebKit

/// Push notifications from the MailHub server (APNs). The app hands its device token to the server for the
/// signed-in user (`POST /api/push/register`) and puts the server address and sign-in in the App Group, where
/// the notification extension reads them to fill in sender and subject. Signing out on the server (or in the
/// GUI) ends the session, and the server stops pushing to this phone by itself.
@MainActor
enum Push {
    private static var deviceToken: String?

    /// At launch and whenever the app comes back: ask for permission once, then register with Apple.
    static func start() {
        let center = UNUserNotificationCenter.current()
        center.getNotificationSettings { settings in
            if settings.authorizationStatus == .notDetermined {
                center.requestAuthorization(options: [.alert, .badge, .sound]) { _, _ in
                    DispatchQueue.main.async { UIApplication.shared.registerForRemoteNotifications() }
                }
            } else {
                DispatchQueue.main.async { UIApplication.shared.registerForRemoteNotifications() }
            }
        }
    }

    static func didRegister(_ token: Data) {
        deviceToken = token.map { String(format: "%02x", $0) }.joined()
        Task { await sync() }
    }

    /// Copy the GUI's sign-in to the App Group and (re)register the device token when either changed.
    /// Called after the web page loads, when the app becomes active and when Apple hands us a token.
    static func sync() async {
        guard let server = AppModel.shared.server else { return }
        let cookies = await WKWebsiteDataStore.default().httpCookieStore.allCookies()
        let session = cookies.first { $0.name == "mh_session" && cookieMatches($0, server) }?.value
        SharedStore.server = server
        SharedStore.session = session
        guard let session, let deviceToken else { return }
        let key = "\(server.absoluteString)|\(deviceToken)|\(session)"  // String.hashValue changes every launch
        let defaults = SharedStore.defaults
        if defaults.string(forKey: "registered") == key { return }
        #if DEBUG
        let environment = "development"
        #else
        let environment = "production"
        #endif
        if let r = try? await SharedStore.post("api/push/register", ["token": deviceToken, "environment": environment]) {
            defaults.set(key, forKey: "registered")
            defaults.set((r["enabled"] as? Bool) ?? false, forKey: "pushActive")
        }
    }

    /// True once the server said it can push to this phone; background refresh then only keeps the badge.
    static var active: Bool { SharedStore.defaults.bool(forKey: "pushActive") && SharedStore.session != nil }

    private static func cookieMatches(_ cookie: HTTPCookie, _ server: URL) -> Bool {
        let domain = cookie.domain.trimmingCharacters(in: CharacterSet(charactersIn: "."))
        return server.host?.hasSuffix(domain) == true
    }
}
