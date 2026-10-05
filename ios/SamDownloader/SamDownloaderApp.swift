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

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let window = UIWindow(windowScene: scene)
        window.overrideUserInterfaceStyle = .dark
        window.rootViewController = MainViewController()
        window.makeKeyAndVisible()
        self.window = window
    }
}

/// Shows "Starting…" until the Python engine answers, then the page.
final class MainViewController: UIViewController {
    static let background = UIColor(red: 15 / 255, green: 16 / 255, blue: 32 / 255, alpha: 1)

    private let spinner = UIActivityIndicatorView(style: .large)
    private let message = UILabel()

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

        PythonHost.waitUntilReady { [weak self] ready in
            ready ? self?.showPage() : self?.showFailure()
        }
    }

    private func showPage() {
        let webView = WebView.make(url: PythonHost.baseURL, background: Self.background)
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
