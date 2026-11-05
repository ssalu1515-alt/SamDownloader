import UIKit

// UIKit rather than a SwiftUI App, so the app runs on every iPhone from iOS 13 up.

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        PythonHost.start()
        return true
    }

    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let config = UISceneConfiguration(name: nil, sessionRole: session.role)
        config.delegateClass = SceneDelegate.self
        return config
    }
}

final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private var main: MainViewController? { window?.rootViewController as? MainViewController }

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let window = UIWindow(windowScene: scene)
        window.overrideUserInterfaceStyle = .dark
        window.rootViewController = MainViewController()
        window.makeKeyAndVisible()
        self.window = window
        connectionOptions.urlContexts.first.map { main?.handle($0.url) }
    }

    // samdownloader://download?url=… (from Share → SamDownloader) and samdownloader://tab/<name>
    func scene(_ scene: UIScene, openURLContexts contexts: Set<UIOpenURLContext>) {
        contexts.first.map { main?.handle($0.url) }
    }

    func sceneDidEnterBackground(_ scene: UIScene) { Downloads.appDidEnterBackground() }
    func sceneWillEnterForeground(_ scene: UIScene) { Downloads.appWillEnterForeground() }
}

/// Shows "Starting…" until the Python engine answers, then the app's screens.
final class MainViewController: UIViewController {
    static let background = UIColor(red: 15 / 255, green: 16 / 255, blue: 32 / 255, alpha: 1)

    private let spinner = UIActivityIndicatorView(style: .large)
    private let message = UILabel()
    private var bridge: WebView.Bridge?
    private var pending: (query: String, value: String)?  // link/tab that arrived before the page

    override var preferredStatusBarStyle: UIStatusBarStyle { .lightContent }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = Self.background

        spinner.color = .white
        spinner.startAnimating()
        message.text = "Starting SamDownloader…"
        message.textColor = UIColor.white.withAlphaComponent(0.8)
        message.textAlignment = .center
        message.numberOfLines = 0
        let stack = UIStackView(arrangedSubviews: [spinner, message])
        stack.axis = .vertical
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerYAnchor.constraint(equalTo: view.centerYAnchor),
            stack.leadingAnchor.constraint(equalTo: view.layoutMarginsGuide.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: view.layoutMarginsGuide.trailingAnchor),
        ])

        // tests/simulator_test.sh starts the app on a tab or link (e.g. SAMDL_START=tab=settings),
        // since opening samdownloader:// from the test tool needs a tap on "Open".
        if let start = ProcessInfo.processInfo.environment["SAMDL_START"], let eq = start.firstIndex(of: "=") {
            pending = (String(start[..<eq]), String(start[start.index(after: eq)...]))
        }

        PythonHost.waitUntilReady { [weak self] ready in
            ready ? self?.showPage() : self?.showFailure()
        }
    }

    /// A link shared to the app, or a tab to show. Any website or app can open samdownloader://
    /// links, so only a plain web link (looked up, never downloaded without a tap) or one of the
    /// app's own tabs is accepted.
    func handle(_ url: URL) {
        guard url.scheme == "samdownloader" else { return }
        let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
        if url.host == "download", let link = parts?.queryItems?.first(where: { $0.name == "url" })?.value,
           link.count <= 2048, let web = URL(string: link), ["http", "https"].contains(web.scheme?.lowercased() ?? ""),
           web.host?.isEmpty == false {
            deliver("samdlOpenLink", link, query: "url")
        } else if url.host == "tab", let tab = url.pathComponents.dropFirst().first,
                  ["download", "history", "accounts", "settings"].contains(tab) {
            deliver("samdlTab", tab, query: "tab")
        }
    }

    private func deliver(_ function: String, _ value: String, query: String) {
        if let bridge, bridge.pageReady {
            bridge.send(function, value)
        } else {
            pending = (query, value)  // added to the page's address when it loads
        }
    }

    private func showPage() {
        var url = PythonHost.baseURL
        if let pending, var parts = URLComponents(url: url, resolvingAgainstBaseURL: false) {
            parts.queryItems = [URLQueryItem(name: pending.query, value: pending.value)]
            url = parts.url ?? url
            self.pending = nil
        }
        let (webView, bridge) = WebView.make(url: url, background: Self.background)
        self.bridge = bridge
        webView.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(webView)
        NSLayoutConstraint.activate([
            webView.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            webView.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            webView.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: view.trailingAnchor),
        ])
    }

    private func showFailure() {
        spinner.stopAnimating()
        spinner.isHidden = true
        message.text = "SamDownloader couldn't start. Close the app and open it again."
        message.textColor = .white
    }
}
