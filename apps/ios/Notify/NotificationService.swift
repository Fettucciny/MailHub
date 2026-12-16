import Foundation
import UserNotifications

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
