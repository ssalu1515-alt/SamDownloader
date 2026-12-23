import Photos
import QuickLook
import UIKit
import UserNotifications
import WebKit

/// Shows SamDownloader's screens (templates/ios.html) and does what needs iOS itself:
/// paste, Photos, share, open, sign-in, notifications. The page calls
/// `window.webkit.messageHandlers.samdl.postMessage({action, ...})`.
enum WebView {
    static func make(url: URL, background: UIColor) -> (WKWebView, Bridge) {
        let bridge = Bridge()
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true
        config.userContentController.add(bridge, name: "samdl")  // keeps the bridge alive
        let webView = WKWebView(frame: .zero, configuration: config)
        webView.isOpaque = false
        webView.backgroundColor = background
        webView.scrollView.backgroundColor = background
        webView.scrollView.contentInsetAdjustmentBehavior = .never  // the page pads for the notch/home bar
        webView.uiDelegate = bridge
        bridge.webView = webView
        webView.load(URLRequest(url: url))
        return (webView, bridge)
    }

    final class Bridge: NSObject, WKScriptMessageHandler, WKUIDelegate, QLPreviewControllerDataSource {
        weak var webView: WKWebView?
        private(set) var pageReady = false
        private var previewURL: URL?

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any], let action = body["action"] as? String else { return }
            let file = (body["path"] as? String).map { URL(fileURLWithPath: $0) }
            switch action {
            case "ready":
                pageReady = true
                let info = Bundle.main.infoDictionary
                reply("samdlVersion", "\(info?["CFBundleShortVersionString"] ?? "1.0") (\(info?["CFBundleVersion"] ?? "1"))")
            case "paste":
                reply("samdlPasted", UIPasteboard.general.string ?? "")
            case "save":
                if let file { saveToPhotos(file) }
            case "share":
                if let file { share(file) }
            case "open":
                if let file { preview(file) }
            case "openFiles":
                openFilesApp()
            case "openURL":  // the update banner's download page, in Safari
                if let url = (body["url"] as? String).flatMap(URL.init(string:)), url.scheme == "https" {
                    DispatchQueue.main.async { UIApplication.shared.open(url) }
                }
            case "login":
                if let site = body["site"] as? String, let name = body["name"] as? String,
                   let url = (body["url"] as? String).flatMap(URL.init(string:)),
                   let domain = body["domain"] as? String, let session = body["session"] as? String {
                    signIn(site: site, name: name, url: url, domain: domain, session: session)
                }
            case "logout":
                if let domain = body["domain"] as? String { Accounts.clearCookies(domain: domain) }
            case "settings":
                if let values = body["values"] as? [String: Any] { Downloads.settings = values }
            case "job":
                Downloads.setActive(job: body["id"] as? String, title: body["title"] as? String)
            case "notifyPermission":
                Downloads.requestNotificationPermission { granted in
                    if !granted { self.reply("samdlNotice", "Turn on notifications for SamDownloader in Settings ▸ Notifications.") }
                }
            default:
                break
            }
        }

        /// Opens a link shared to the app, or a tab, once the page can take it.
        func send(_ function: String, _ text: String) { reply(function, text) }

        // MARK: Photos, share, open

        private func saveToPhotos(_ file: URL) {
            if #available(iOS 14, *) {
                PHPhotoLibrary.requestAuthorization(for: .addOnly) { status in
                    guard status == .authorized || status == .limited else {
                        self.reply("samdlNotice", "Allow SamDownloader to add to Photos in Settings ▸ Privacy ▸ Photos.")
                        return
                    }
                    self.addToPhotos(file)
                }
            } else {
                // iOS 13 asks for add-only access by itself when the video is added.
                addToPhotos(file)
            }
        }

        private func addToPhotos(_ file: URL) {
            let isImage = ["jpg", "jpeg", "png", "webp", "heic", "gif"].contains(file.pathExtension.lowercased())
            PHPhotoLibrary.shared().performChanges({
                if isImage {  // photos of an Instagram photo post
                    PHAssetCreationRequest.creationRequestForAssetFromImage(atFileURL: file)
                } else {
                    PHAssetCreationRequest.creationRequestForAssetFromVideo(atFileURL: file)
                }
            }) { ok, error in
                self.reply("samdlNotice", ok ? "Saved to Photos." : "Couldn't save to Photos: \(error?.localizedDescription ?? "unknown error")")
            }
        }

        private func share(_ file: URL) {
            DispatchQueue.main.async {
                guard let webView = self.webView else { return }
                let sheet = UIActivityViewController(activityItems: [file], applicationActivities: nil)
                sheet.popoverPresentationController?.sourceView = webView  // iPad
                sheet.popoverPresentationController?.sourceRect = CGRect(x: webView.bounds.midX, y: webView.bounds.midY, width: 1, height: 1)
                self.present(sheet)
            }
        }

        private func preview(_ file: URL) {
            DispatchQueue.main.async {
                self.previewURL = file
                let viewer = QLPreviewController()
                viewer.dataSource = self
                self.present(viewer)
            }
        }

        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { previewURL == nil ? 0 : 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem {
            (previewURL ?? URL(fileURLWithPath: "/")) as NSURL
        }

        private func openFilesApp() {
            DispatchQueue.main.async {
                // shareddocuments:// opens the Files app at a folder of this app.
                let path = PythonHost.downloadsDir.path.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? ""
                if let url = URL(string: "shareddocuments://" + path) {
                    UIApplication.shared.open(url) { ok in
                        if !ok { self.reply("samdlNotice", "Open the Files app → On My iPhone → SamDownloader.") }
                    }
                }
            }
        }

        // MARK: Sign in

        private func signIn(site: String, name: String, url: URL, domain: String, session: String) {
            DispatchQueue.main.async {
                let login = LoginViewController(site: site, name: name, url: url, domain: domain, session: session) { ok in
                    if ok { self.reply("samdlSignedIn", site) }
                }
                let nav = UINavigationController(rootViewController: login)
                nav.modalPresentationStyle = .fullScreen
                self.present(nav)
            }
        }

        // MARK: Page dialogs (confirm / alert would otherwise be ignored)

        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
            let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
            present(alert, orElse: completionHandler)
        }

        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(false) })
            alert.addAction(UIAlertAction(title: "Delete", style: .destructive) { _ in completionHandler(true) })
            present(alert, orElse: { completionHandler(false) })
        }

        // MARK: Helpers

        private func present(_ controller: UIViewController, orElse fallback: (() -> Void)? = nil) {
            guard var top = webView?.window?.rootViewController else { fallback?(); return }
            while let next = top.presentedViewController { top = next }
            top.present(controller, animated: true)
        }

        /// Calls a JS function on the page with a single string argument.
        private func reply(_ function: String, _ text: String) {
            guard let data = try? JSONSerialization.data(withJSONObject: [text]),
                  let json = String(data: data, encoding: .utf8) else { return }
            DispatchQueue.main.async {
                self.webView?.evaluateJavaScript("window.\(function) && window.\(function)(...\(json))")
            }
        }
    }
}

/// The site's own sign-in page. Once the site's session cookie appears, its cookies are
/// handed to the engine (POST /api/cookies) so downloads can use the login.
final class LoginViewController: UIViewController, WKNavigationDelegate {
    private let site: String, name: String, url: URL, domain: String, session: String
    private let done: (Bool) -> Void
    private var webView: WKWebView!
    private var timer: Timer?
    private var finished = false

    init(site: String, name: String, url: URL, domain: String, session: String, done: @escaping (Bool) -> Void) {
        self.site = site; self.name = name; self.url = url; self.domain = domain; self.session = session; self.done = done
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        title = "Log in to \(name)"
        view.backgroundColor = MainViewController.background
        navigationItem.leftBarButtonItem = UIBarButtonItem(barButtonSystemItem: .cancel, target: self, action: #selector(cancel))
        navigationItem.rightBarButtonItem = UIBarButtonItem(barButtonSystemItem: .done, target: self, action: #selector(doneTapped))

        webView = WKWebView(frame: view.bounds, configuration: WKWebViewConfiguration())
        webView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        webView.navigationDelegate = self
        view.addSubview(webView)
        webView.load(URLRequest(url: url))
        timer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in self?.check(closing: false) }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { check(closing: false) }

    @objc private func cancel() { close(false) }
    @objc private func doneTapped() { check(closing: true) }

    private func check(closing: Bool) {
        guard !finished else { return }
        Accounts.cookies(domain: domain) { cookies in
            guard cookies.contains(where: { $0.name == self.session }) else {
                if closing { self.close(false) }
                return
            }
            self.finished = true
            Accounts.save(site: self.site, cookies: cookies) { ok in self.close(ok) }
        }
    }

    private func close(_ ok: Bool) {
        timer?.invalidate()
        DispatchQueue.main.async {
            self.dismiss(animated: true)
            self.done(ok)
        }
    }
}

enum Accounts {
    static func belongs(_ cookie: HTTPCookie, to domain: String) -> Bool {
        let host = cookie.domain.trimmingCharacters(in: CharacterSet(charactersIn: ".")).lowercased()
        return host == domain || host.hasSuffix("." + domain)
    }

    static func cookies(domain: String, _ done: @escaping ([HTTPCookie]) -> Void) {
        DispatchQueue.main.async {
            WKWebsiteDataStore.default().httpCookieStore.getAllCookies { all in
                done(all.filter { belongs($0, to: domain) })
            }
        }
    }

    static func clearCookies(domain: String) {
        cookies(domain: domain) { list in
            let store = WKWebsiteDataStore.default().httpCookieStore
            list.forEach { store.delete($0) }
        }
    }

    static func save(site: String, cookies: [HTTPCookie], _ done: @escaping (Bool) -> Void) {
        let year = Date().addingTimeInterval(365 * 24 * 3600).timeIntervalSince1970
        let list: [[String: Any]] = cookies.map { c in
            ["name": c.name, "value": c.value, "domain": c.domain, "path": c.path,
             // Session cookies have no expiry; keep them for a year like the desktop app.
             "expires": Int(c.expiresDate?.timeIntervalSince1970 ?? year),
             "secure": c.isSecure, "httponly": c.isHTTPOnly]
        }
        var request = URLRequest(url: PythonHost.baseURL.appendingPathComponent("api/cookies"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(PythonHost.token, forHTTPHeaderField: "X-SamDL-Token")
        request.httpBody = try? JSONSerialization.data(withJSONObject: ["site": site, "cookies": list])
        URLSession.shared.dataTask(with: request) { _, response, _ in
            done((response as? HTTPURLResponse)?.statusCode == 200)
        }.resume()
    }
}

/// Keeps downloads going a little while the app is in the background, keeps the screen
/// on, and notifies when a download finishes after the user left the app.
enum Downloads {
    static var settings: [String: Any] = [:]
    private static var job: String?
    private static var title = ""
    private static var backgroundTask = UIBackgroundTaskIdentifier.invalid
    private static var watcher: Timer?

    private static func setting(_ key: String, _ fallback: Bool) -> Bool { settings[key] as? Bool ?? fallback }

    static func setActive(job id: String?, title name: String?) {
        DispatchQueue.main.async {
            job = id
            title = name ?? ""
            UIApplication.shared.isIdleTimerDisabled = id != nil && setting("awake", true)
            if id != nil && setting("notify", true) { requestNotificationPermission { _ in } }
            if id == nil { stopWatching() }
        }
    }

    static func requestNotificationPermission(_ done: @escaping (Bool) -> Void) {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { granted, _ in
            DispatchQueue.main.async { done(granted) }
        }
    }

    /// Called when the app goes to the background.
    static func appDidEnterBackground() {
        guard let id = job, backgroundTask == .invalid else { return }
        backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "SamDownloader download") {
            notify("Download paused", "Open SamDownloader to finish \"\(title)\".")
            stopWatching()
        }
        watcher = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { _ in
            URLSession.shared.dataTask(with: PythonHost.baseURL.appendingPathComponent("api/progress/\(id)")) { data, _, _ in
                guard let data, let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let status = json["status"] as? String else { return }
                DispatchQueue.main.async {
                    switch status {
                    case "done": notify("Download finished", title); stopWatching()
                    case "error": notify("Download failed", json["error"] as? String ?? title); stopWatching()
                    case "cancelled": stopWatching()
                    default: break
                    }
                }
            }.resume()
        }
    }

    /// Called when the app comes back: the page shows the progress itself again.
    static func appWillEnterForeground() { stopWatching() }

    private static func stopWatching() {
        watcher?.invalidate()
        watcher = nil
        if backgroundTask != .invalid {
            UIApplication.shared.endBackgroundTask(backgroundTask)
            backgroundTask = .invalid
        }
    }

    private static func notify(_ heading: String, _ body: String) {
        guard setting("notify", true) else { return }
        let content = UNMutableNotificationContent()
        content.title = heading
        content.body = body
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }
}
