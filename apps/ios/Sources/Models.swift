import Foundation

// What the MailHub server's API returns (server/core/mailhub/main.py). Decoded with .convertFromSnakeCase.

struct Person: Codable, Hashable {
    var name: String?
    var email: String
    var display: String { (name?.isEmpty == false ? name! : email) }
}

struct Folder: Codable, Identifiable, Hashable {
    let id: Int
    let path: String
    let name: String
    let special: String?
    let total: Int?
    let unread: Int
}

struct Account: Codable, Identifiable, Hashable {
    let id: Int
    let email: String
    let name: String?
    let preset: String?
    let kind: String?
    let status: String?
    let error: String?
    let label: String?
    var signature: String?
    /// What this account's provider takes in one mail, in bytes, and its name ("" when it's MailHub's own limit).
    let attachLimit: Int?
    let attachLimitOf: String?
    var folders: [Folder]?

    var inbox: Folder? { folders?.first { $0.special == "inbox" } }
    var provider: Provider { Provider(account: self) }
}

enum Provider {
    case gmail, outlook, illinois, other

    init(account: Account) {
        let mail = account.email.lowercased()
        if mail.hasSuffix("illinois.edu") || account.preset == "illinois" { self = .illinois }
        else if account.preset == "gmail" || mail.hasSuffix("@gmail.com") || mail.hasSuffix("@googlemail.com") { self = .gmail }
        else if account.preset == "outlook" || account.preset == "microsoft365" ||
                    ["@outlook.com", "@hotmail.com", "@live.com", "@msn.com"].contains(where: mail.hasSuffix) { self = .outlook }
        else { self = .other }
    }
}

struct MessageSummary: Codable, Identifiable, Hashable {
    let id: Int
    let accountId: Int
    let folderId: Int
    let subject: String
    let fromName: String
    let from: String
    let date: Double?
    var seen: Bool
    var flagged: Bool
    let answered: Bool
    let hasAtt: Bool
    let snippet: String
    let spamNote: String?
    let suspicious: Bool?
    /// In a list grouped into conversations: the whole conversation this row stands for.
    let thread: Conversation?
    let folderSpecial: String?

    var sender: String { fromName.isEmpty ? from : fromName }
    /// Everyone in the conversation, or just the sender.
    var people: String {
        guard let t = thread, t.count > 1 else { return sender }
        let short = t.people.map { p in t.people.count > 1 && !p.contains(",") ? String(p.split(separator: " ").first ?? "") : p }
        return short.joined(separator: ", ")
    }
    /// The mails an action on this row covers.
    var covers: [Int] { thread?.ids ?? [id] }
    var when: Date { Date(timeIntervalSince1970: date ?? 0) }
}

struct Conversation: Codable, Hashable {
    let count: Int
    let ids: [Int]
    let unread: Int
    let people: [String]
}

struct ConversationPage: Codable { let messages: [MessageSummary] }

struct MessagePage: Codable {
    let messages: [MessageSummary]
    let more: Bool
}

struct Attachment: Codable, Hashable {
    let index: Int
    let name: String?
    let type: String?
    let size: Int?
}

struct MessageDetail: Codable {
    let id: Int
    let accountId: Int
    let subject: String
    let fromName: String
    let from: String
    let date: Double?
    var seen: Bool
    var flagged: Bool
    let to: [Person]
    let cc: [Person]?
    let folderSpecial: String?
    let folderName: String?
    let accountEmail: String?
    let attachments: [Attachment]?
    let suspicious: Bool?
    let riskReasons: [String]?
    let hasInvite: Bool?
    let unsubscribe: Unsubscribe?
    var eventChanges: [EventChange]?

    var sender: String { fromName.isEmpty ? from : fromName }
}

struct Quote: Codable {
    let subject: String
    let replyHtml: String
    let forwardHtml: String
    let replyTo: [Person]
    let replyAllCc: [Person]
    let accountId: Int
    let attachments: [Attachment]?
}

struct ActionResult: Codable { let ok: Bool?; let undo: String? }

struct UserInfo: Codable { let id: Int; let username: String; let display: String?; let isAdmin: Bool; let spamMode: String? }
struct ServerState: Codable { let user: UserInfo?; let build: String? }
struct LoginResult: Codable { let ok: Bool?; let token: String? }

// ---------------------------------------------------------------- calendar
struct CalendarInfo: Codable, Hashable { let url: String; let name: String; let color: String; let `default`: Bool; let error: String? }

struct CalendarEvent: Codable, Identifiable, Hashable {
    let uid: String
    let title: String
    let location: String?
    let notes: String?
    let allDay: Bool
    let start: Double
    let end: Double
    let startDate: String?
    let endDate: String?
    let recurring: Bool?
    let href: String?
    let calendar: String?
    let flight: FlightTimes?

    var id: String { "\(uid)|\(start)" }
    var startDateValue: Date { Date(timeIntervalSince1970: start) }
    var endDateValue: Date { Date(timeIntervalSince1970: end) }
}

struct CalendarRange: Codable {
    let connected: Bool?
    let calendars: [CalendarInfo]
    let events: [CalendarEvent]
}

// ---------------------------------------------------------------- screening
struct ScreeningItem: Codable, Identifiable, Hashable {
    let key: String
    let kind: String          // mail | calendar
    let action: String?
    var place: String?        // mail: inbox | junk, where it is now (blue | purple)
    var choice: String?       // mail: real | junk once scored
    let when: Double?
    let title: String
    let from: String
    let summary: String
    let reason: String
    let messageId: Int?
    let start: Double?
    var state: String         // open | done (mail) | kept | reverted (calendar)
    let keepLabel: String
    let revertLabel: String
    let canReopen: Bool?

    var id: String { key }
}

struct ScreeningList: Codable { let items: [ScreeningItem]; let open: Int }

// ---------------------------------------------------------------- settings
struct CalendarSettings: Codable {
    let connected: Bool
    let username: String?
    let calendar: String?
    let auto: Bool
}

struct ContactHit: Codable, Hashable { let name: String?; let email: String }
struct ContactList: Codable { let people: [ContactHit] }
