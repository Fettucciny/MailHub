import SwiftUI
import UIKit
import UserNotifications
import WebKit

/// The MailHub web GUI in a WKWebView. The page talks to us through `window.webkit.messageHandlers.mailhub`:
///   {type: "notify", title, body}   {type: "badge", count}   {type: "open", url}   {type: "changeServer"}
struct WebContainer: UIViewRepresentable {
    let server: URL

    func makeCoordinator() -> Coordinator { Coordinator(server: server) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.allowsInlineMediaPlayback = true
        let ucc = WKUserContentController()
        ucc.add(WeakHandler(context.coordinator), name: "mailhub")
        ucc.addUserScript(WKUserScript(source: "window.MailHubNative = { platform: 'ios' };",
                                       injectionTime: .atDocumentStart, forMainFrameOnly: true))
        config.userContentController = ucc

        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        web.allowsBackForwardNavigationGestures = false
        web.scrollView.contentInsetAdjustmentBehavior = .automatic
        let refresh = UIRefreshControl()
        refresh.addTarget(context.coordinator, action: #selector(Coordinator.pulled(_:)), for: .valueChanged)
        web.scrollView.refreshControl = refresh
        context.coordinator.web = web
        AppModel.shared.webView = web
        // opened from a notification before the page existed: go straight to that message
        if let id = AppModel.shared.pendingMessage, var comps = URLComponents(url: server, resolvingAgainstBaseURL: false) {
            comps.fragment = "m=\(id)"
            AppModel.shared.pendingMessage = nil
            web.load(URLRequest(url: comps.url ?? server))
        } else {
            web.load(URLRequest(url: server))
        }
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, WKDownloadDelegate {
        let server: URL
        weak var web: WKWebView?
        private var downloads: [ObjectIdentifier: URL] = [:]
        private var observers: [NSObjectProtocol] = []

        init(server: URL) {
            self.server = server
            super.init()
            observers.append(NotificationCenter.default.addObserver(forName: .mailHubOpenMessage, object: nil, queue: .main) { [weak self] n in
                if let id = n.object as? Int, let web = self?.web {
                    AppModel.shared.pendingMessage = nil
                    web.evaluateJavaScript("location.hash = 'm=\(id)'")
                }
            })
            observers.append(NotificationCenter.default.addObserver(forName: .mailHubBecameActive, object: nil, queue: .main) { [weak self] _ in
                self?.web?.evaluateJavaScript("window.dispatchEvent(new Event('mailhub-resume'))")
            })
        }

        deinit { observers.forEach { NotificationCenter.default.removeObserver($0) } }

        @objc func pulled(_ sender: UIRefreshControl) {
            web?.reload()
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { sender.endRefreshing() }
        }

        // ---------------------------------------------------------------- page → app
        func userContentController(_ ucc: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any], let type = body["type"] as? String else { return }
            switch type {
            case "notify":
                let content = UNMutableNotificationContent()
                content.title = body["title"] as? String ?? "MailHub"
                content.body = body["body"] as? String ?? ""
                content.sound = .default
                if let id = body["message"] as? Int { content.userInfo = ["message": id] }
                UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
            case "badge":
                let count = body["count"] as? Int ?? 0
                UNUserNotificationCenter.current().setBadgeCount(count)
            case "open":
                if let s = body["url"] as? String, let url = URL(string: s) { UIApplication.shared.open(url) }
            case "changeServer":
                AppModel.shared.choosingServer = true
            case "askNotifications":
                UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge, .sound]) { _, _ in }
            default:
                break
            }
        }

        // ---------------------------------------------------------------- navigation
        private func isOurs(_ url: URL) -> Bool {
            url.host == server.host && url.port == server.port && url.scheme == server.scheme
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url else { return decisionHandler(.allow) }
            if url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" { return decisionHandler(.allow) }
            if !isOurs(url) {
                // links in mail, Microsoft sign-in pages, help links: Safari (or the right app for mailto/tel)
                if action.targetFrame?.isMainFrame ?? true || action.navigationType == .linkActivated {
                    UIApplication.shared.open(url)
                    return decisionHandler(.cancel)
                }
                return decisionHandler(.allow)  // images and styles inside the mail frame
            }
            if action.shouldPerformDownload { return decisionHandler(.download) }
            decisionHandler(.allow)
        }

        func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                     decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
            if let http = response.response as? HTTPURLResponse,
               let disp = http.value(forHTTPHeaderField: "Content-Disposition"), disp.lowercased().hasPrefix("attachment") {
                return decisionHandler(.download)
            }
            decisionHandler(response.canShowMIMEType ? .allow : .download)
        }

        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            // target=_blank links (every link inside a mail)
            if let url = action.request.url {
                if isOurs(url) { webView.load(action.request) } else { UIApplication.shared.open(url) }
            }
            return nil
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            Task { @MainActor in await Push.sync() }  // a sign-in or sign-out changes the session cookie
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            showOffline(error)
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

        private func showOffline(_ error: Error) {
            let msg = error.localizedDescription.replacingOccurrences(of: "'", with: "\\'")
            let html = """
            <html><head><meta name=viewport content='width=device-width,initial-scale=1'></head>
            <body style='font:17px -apple-system;padding:40px 24px;text-align:center;color:#667085'>
            <h2 style='color:#1d2129'>Can't reach MailHub</h2><p>\(msg)</p>
            <p><a href='\(server.absoluteString)' style='color:#1f6feb'>Try again</a></p>
            <p><a href='#' onclick="webkit.messageHandlers.mailhub.postMessage({type:'changeServer'})" style='color:#1f6feb'>Change server</a></p>
            </body></html>
            """
            web?.loadHTMLString(html, baseURL: server)
        }

        // ---------------------------------------------------------------- downloads (attachments, .eml)
        func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
            download.delegate = self
        }

        func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
            download.delegate = self
        }

        func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                      completionHandler: @escaping (URL?) -> Void) {
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let dest = dir.appendingPathComponent(suggestedFilename.isEmpty ? "attachment" : suggestedFilename)
            downloads[ObjectIdentifier(download)] = dest
            completionHandler(dest)
        }

        func downloadDidFinish(_ download: WKDownload) {
            guard let file = downloads.removeValue(forKey: ObjectIdentifier(download)) else { return }
            DispatchQueue.main.async { self.share(file) }
        }

        func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
            downloads.removeValue(forKey: ObjectIdentifier(download))
        }

        private func share(_ file: URL) {
            guard let web, let root = web.window?.rootViewController else { return }
            var top = root
            while let presented = top.presentedViewController { top = presented }
            let sheet = UIActivityViewController(activityItems: [file], applicationActivities: nil)
            sheet.popoverPresentationController?.sourceView = web
            sheet.popoverPresentationController?.sourceRect = CGRect(x: web.bounds.midX, y: web.bounds.midY, width: 1, height: 1)
            top.present(sheet, animated: true)
        }
    }
}

/// WKUserContentController keeps a strong reference to its handlers; this breaks the cycle.
final class WeakHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ ucc: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(ucc, didReceive: message)
    }
}
