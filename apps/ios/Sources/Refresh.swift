import BackgroundTasks
import Foundation
import UserNotifications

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

    static func check() async {
        guard SharedStore.session != nil else { return }
        do {
            let page: Page = try await SharedStore.get("api/messages?folder=unread&limit=20")
            let accounts: [Account] = try await SharedStore.get("api/folders")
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
