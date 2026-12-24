import Foundation
import UserNotifications

private struct ChangedEvent: Decodable { let title: String; let status: String?; let change: String? }

/// Runs on the phone before iOS shows a MailHub push. The push itself says only "New mail" (so Apple never
/// carries a sender or subject); here we ask the MailHub server for them and rewrite the notification.
/// If the server can't be reached in time (away from home without the public address), "New mail" shows.
final class NotificationService: UNNotificationServiceExtension {
    private var handler: ((UNNotificationContent) -> Void)?
    private var content: UNMutableNotificationContent?
    private var task: Task<Void, Never>?

    override func didReceive(_ request: UNNotificationRequest, withContentHandler handler: @escaping (UNNotificationContent) -> Void) {
        self.handler = handler
        let content = (request.content.mutableCopy() as? UNMutableNotificationContent) ?? UNMutableNotificationContent()
        self.content = content
        // A push that replaces an earlier one because its mail went to Junk soon after (the server's Pusher._junked)
        let junked = (request.content.userInfo["junked"] as? [Any])?.compactMap { ($0 as? NSNumber)?.intValue } ?? []
        if !junked.isEmpty {
            let place = "Moved to Junk in " + ((request.content.userInfo["provider"] as? String) ?? "your mail")
            task = Task {
                if let summary: PushSummary = try? await SharedStore.get(
                    "api/push/summary?ids=" + junked.map(String.init).joined(separator: ","), timeout: 20),
                   !summary.items.isEmpty {
                    let items = summary.items
                    if items.count == 1, let m = items.first {
                        content.title = m.from.isEmpty ? "MailHub" : m.from
                        content.body = place + (m.subject.isEmpty ? "" : ": " + m.subject)
                    } else {
                        content.title = place
                        content.body = items.prefix(4).map { "\($0.from): \($0.subject)" }.joined(separator: "\n")
                    }
                }
                finish()
            }
            return
        }
        // A later mail moved or cancelled an event: which, and what changed
        if let event = (request.content.userInfo["event"] as? NSNumber)?.intValue {
            task = Task {
                if let e: ChangedEvent = try? await SharedStore.get("api/calendar/events/\(event)", timeout: 20), let change = e.change {
                    content.title = (e.status == "cancelled" ? "Cancelled: " : "Changed: ") + e.title
                    content.body = change
                }
                finish()
            }
            return
        }
        let ids = (request.content.userInfo["ids"] as? [Any])?.compactMap { ($0 as? NSNumber)?.intValue } ?? []
        guard !ids.isEmpty else { return finish() }
        if ids.count == 1 { content.userInfo["message"] = ids[0] }

        task = Task {
            if let summary: PushSummary = try? await SharedStore.get(
                "api/push/summary?ids=" + ids.map(String.init).joined(separator: ","), timeout: 20) {
                let items = summary.items
                if items.count == 1, let m = items.first {
                    content.title = m.from.isEmpty ? "New mail" : m.from
                    content.body = m.subject.isEmpty ? "(no subject)" : m.subject
                } else if !items.isEmpty {
                    let count = (request.content.userInfo["count"] as? NSNumber)?.intValue ?? items.count
                    content.title = "\(max(count, items.count)) new messages"
                    content.body = items.prefix(4).map { "\($0.from): \($0.subject)" }.joined(separator: "\n")
                }
            }
            finish()
        }
    }

    override func serviceExtensionTimeWillExpire() {
        task?.cancel()
        finish()  // show what we have ("New mail")
    }

    private let lock = NSLock()

    private func finish() {  // called once, from the task or from the time limit, whichever comes first
        lock.lock()
        let handler = self.handler
        self.handler = nil
        lock.unlock()
        if let handler, let content { handler(content) }
    }
}
