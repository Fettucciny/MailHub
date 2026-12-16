import BackgroundTasks
import Foundation
import UserNotifications
import WebKit

/// Background check for new mail, the fallback for when server pushes are off. iOS wakes the app
/// now and then (iOS decides how often, typically every 15 min to a few hours) and we ask the server.
enum Refresh {
    static let taskID = "com.fettucciny.mailhub.refresh"

    static func schedule() {
        let req = BGAppRefreshTaskRequest(identifier: taskID)
        req.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
        try? BGTaskScheduler.shared.submit(req)
    }

    static func handle(_ task: BGAppRefreshTask) {
        schedule()
        let work = Task {
            await check()
            task.setTaskCompleted(success: true)
        }
        task.expirationHandler = { work.cancel() }
    }

    struct Summary: Decodable {
        let id: Int
        let from_name: String
        let from: String
        let subject: String
    }

    struct Page: Decodable { let messages: [Summary] }

    struct Folder: Decodable { let special: String?; let unread: Int }
    struct Account: Decodable { let folders: [Folder] }

    /// The web GUI's session cookie, used as a bearer token (the server accepts both).
    @MainActor
    static func sessionToken(for server: URL) async -> String? {
        let cookies = await WKWebsiteDataStore.default().httpCookieStore.allCookies()
        return cookies.first { $0.name == "mh_session" && server.host?.hasSuffix($0.domain.trimmingCharacters(in: CharacterSet(charactersIn: "."))) == true }?.value
    }

    static func get<T: Decodable>(_ server: URL, _ path: String, token: String) async throws -> T {
        var comps = URLComponents(url: server, resolvingAgainstBaseURL: false)!
        let parts = path.split(separator: "?", maxSplits: 1).map(String.init)
        comps.path = "/" + parts[0]
        comps.query = parts.count > 1 ? parts[1] : nil
        var req = URLRequest(url: comps.url!)
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.timeoutInterval = 20
        let (data, _) = try await URLSession.shared.data(for: req)
        return try JSONDecoder().decode(T.self, from: data)
    }

    static func check() async {
        guard let s = UserDefaults.standard.string(forKey: "server"), let server = URL(string: s),
              let token = await sessionToken(for: server) else { return }
        do {
            let page: Page = try await get(server, "api/messages?folder=unread&limit=20", token: token)
            let accounts: [Account] = try await get(server, "api/folders", token: token)
            let unread = accounts.flatMap { $0.folders }.filter { $0.special == "inbox" }.reduce(0) { $0 + $1.unread }
            try? await UNUserNotificationCenter.current().setBadgeCount(unread)

            // with server pushes on, new mail is announced by the push; this check only keeps the badge right
            if await Push.active { return }
            let defaults = UserDefaults.standard
            let newest = page.messages.map(\.id).max() ?? 0
            guard defaults.object(forKey: "lastNotified") != nil else {
                defaults.set(newest, forKey: "lastNotified")  // first run: don't announce old mail
                return
            }
            let last = defaults.integer(forKey: "lastNotified")
            let fresh = page.messages.filter { $0.id > last }
            guard !fresh.isEmpty else { return }
            defaults.set(max(newest, last), forKey: "lastNotified")
            let content = UNMutableNotificationContent()
            if fresh.count == 1, let m = fresh.first {
                content.title = m.from_name.isEmpty ? m.from : m.from_name
                content.body = m.subject
                content.userInfo = ["message": m.id]
            } else {
                content.title = "\(fresh.count) new messages"
                content.body = fresh.prefix(4).map { "\($0.from_name.isEmpty ? $0.from : $0.from_name): \($0.subject)" }
                    .joined(separator: "\n")
            }
            content.sound = .default
            try? await UNUserNotificationCenter.current().add(
                UNNotificationRequest(identifier: "mailhub-new", content: content, trigger: nil))
        } catch {
            // offline or signed out: try again next time
        }
    }
}
