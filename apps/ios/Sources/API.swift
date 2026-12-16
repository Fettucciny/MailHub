import Foundation
import WebKit

struct APIError: LocalizedError {
    let status: Int
    let message: String
    var errorDescription: String? { message }
}

/// The MailHub server's JSON API, signed in with the session token as a Bearer token (no CSRF header needed).
enum API {
    static var server: URL? { SharedStore.server }

    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    static func url(_ path: String) -> URL? {
        guard let server, var comps = URLComponents(url: server, resolvingAgainstBaseURL: false) else { return nil }
        let parts = path.split(separator: "?", maxSplits: 1).map(String.init)
        comps.path = "/" + parts[0]
        comps.percentEncodedQuery = parts.count > 1 ? parts[1] : nil
        return comps.url
    }

    static func request(_ method: String, _ path: String, body: [String: Any]? = nil,
                        auth: Bool = true, timeout: TimeInterval = 30) async throws -> Data {
        guard let url = url(path) else { throw APIError(status: 0, message: "No server chosen") }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = timeout
        if auth, let session = SharedStore.session {
            req.setValue("Bearer \(session)", forHTTPHeaderField: "Authorization")
        } else {
            req.setValue("1", forHTTPHeaderField: "X-MailHub")
        }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, response) = try await URLSession.shared.data(for: req)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            let msg = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["error"] as? String
            if status == 401 && auth { await MainActor.run { AppModel.shared.signedOut() } }
            throw APIError(status: status, message: msg ?? HTTPURLResponse.localizedString(forStatusCode: status).capitalized)
        }
        return data
    }

    static func get<T: Decodable>(_ path: String, as _: T.Type = T.self) async throws -> T {
        try decoder.decode(T.self, from: try await request("GET", path))
    }

    @discardableResult
    static func post<T: Decodable>(_ path: String, _ body: [String: Any], as _: T.Type = T.self) async throws -> T {
        try decoder.decode(T.self, from: try await request("POST", path, body: body))
    }

    static func send(_ method: String, _ path: String, _ body: [String: Any] = [:]) async throws {
        _ = try await request(method, path, body: body)
    }

    static func q(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed.subtracting(CharacterSet(charactersIn: "&+=?"))) ?? s
    }

    // ------------------------------------------------------------ sign-in
    static func login(server: URL, username: String, password: String) async throws -> String {
        SharedStore.server = server
        let data = try await request("POST", "api/login", body: ["username": username, "password": password], auth: false)
        guard let token = try decoder.decode(LoginResult.self, from: data).token else {
            throw APIError(status: 0, message: "The server didn't return a sign-in")
        }
        return token
    }

    /// The mail body web view loads the server's pages (and their cid: pictures) with the session cookie.
    @MainActor
    static func installCookie() async {
        guard let server, let host = server.host, let session = SharedStore.session else { return }
        var props: [HTTPCookiePropertyKey: Any] = [.name: "mh_session", .value: session, .domain: host, .path: "/",
                                                   .expires: Date().addingTimeInterval(180 * 86400)]
        if server.scheme == "https" { props[.secure] = "TRUE" }
        if let cookie = HTTPCookie(properties: props) {
            await WKWebsiteDataStore.default().httpCookieStore.setCookie(cookie)
        }
    }

    @MainActor
    static func clearCookies() async {
        let store = WKWebsiteDataStore.default().httpCookieStore
        for c in await store.allCookies() where c.name == "mh_session" { await store.deleteCookie(c) }
    }
}

/// Live events from the server (`/api/events` WebSocket): new mail, folder counts, calendar changes.
@MainActor
final class LiveEvents {
    static let shared = LiveEvents()
    private var task: URLSessionWebSocketTask?
    private var listeners: [UUID: ([String: Any]) -> Void] = [:]
    private var retry: Task<Void, Never>?

    func listen(_ fn: @escaping ([String: Any]) -> Void) -> UUID {
        let id = UUID()
        listeners[id] = fn
        return id
    }

    func remove(_ id: UUID) { listeners[id] = nil }

    func start() {
        stop()
        guard let url = API.url("api/events"), let session = SharedStore.session,
              var comps = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return }
        comps.scheme = url.scheme == "https" ? "wss" : "ws"
        var req = URLRequest(url: comps.url!)
        req.setValue("Bearer \(session)", forHTTPHeaderField: "Authorization")
        let t = URLSession.shared.webSocketTask(with: req)
        task = t
        t.resume()
        receive(t)
    }

    func stop() {
        retry?.cancel()
        task?.cancel(with: .goingAway, reason: nil)
        task = nil
    }

    private func receive(_ t: URLSessionWebSocketTask) {
        t.receive { [weak self] result in
            Task { @MainActor in
                guard let self, self.task === t else { return }
                switch result {
                case .success(let message):
                    if case .string(let text) = message,
                       let obj = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any] {
                        self.listeners.values.forEach { $0(obj) }
                    }
                    self.receive(t)
                case .failure:
                    self.task = nil
                    self.retry = Task { @MainActor in
                        try? await Task.sleep(for: .seconds(5))
                        if !Task.isCancelled, SharedStore.session != nil { self.start() }
                    }
                }
            }
        }
    }
}
