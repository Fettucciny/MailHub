import Foundation

/// What the app shares with its notification extension, through the App Group: the server's address and the
/// sign-in (the web GUI's session token, which the server also accepts as a Bearer token).
enum SharedStore {
    static let group = "group.com.fettucciny.mailhub"
    static var defaults: UserDefaults { UserDefaults(suiteName: group) ?? .standard }

    static var server: URL? {
        get { defaults.string(forKey: "server").flatMap(URL.init(string:)) }
        set { defaults.set(newValue?.absoluteString, forKey: "server") }
    }

    static var session: String? {
        get { defaults.string(forKey: "session") }
        set { defaults.set(newValue, forKey: "session") }
    }

    /// GET a JSON API path with the shared sign-in.
    static func get<T: Decodable>(_ path: String, timeout: TimeInterval = 20) async throws -> T {
        guard let server, let session else { throw URLError(.userAuthenticationRequired) }
        var comps = URLComponents(url: server, resolvingAgainstBaseURL: false)!
        let parts = path.split(separator: "?", maxSplits: 1).map(String.init)
        comps.path = "/" + parts[0]
        comps.query = parts.count > 1 ? parts[1] : nil
        var req = URLRequest(url: comps.url!)
        req.setValue("Bearer \(session)", forHTTPHeaderField: "Authorization")
        req.timeoutInterval = timeout
        let (data, response) = try await URLSession.shared.data(for: req)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return try JSONDecoder().decode(T.self, from: data)
    }

    /// POST JSON with the shared sign-in (Bearer requests need no X-MailHub header).
    @discardableResult
    static func post(_ path: String, _ body: [String: Any], timeout: TimeInterval = 20) async throws -> [String: Any] {
        guard let server, let session else { throw URLError(.userAuthenticationRequired) }
        var req = URLRequest(url: server.appendingPathComponent(path))
        req.httpMethod = "POST"
        req.setValue("Bearer \(session)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        req.timeoutInterval = timeout
        let (data, response) = try await URLSession.shared.data(for: req)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }
}

/// `GET /api/push/summary?ids=`: sender and subject of new mail, asked for by the extension.
struct PushSummary: Decodable {
    struct Item: Decodable { let id: Int; let from: String; let subject: String }
    let items: [Item]
    let unread: Int
}
