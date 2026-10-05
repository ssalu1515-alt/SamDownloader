import MobileCoreServices
import UIKit

/// "Share → SamDownloader" from YouTube, Instagram, TikTok, Safari…: takes the shared link
/// and opens the app with it (samdownloader://download?url=…), like the Android app.
final class ShareViewController: UIViewController {
    private var handled = false

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .clear
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        guard !handled else { return }
        handled = true
        findLink { link in
            DispatchQueue.main.async { self.open(link) }
        }
    }

    /// The first web link among the shared items (a URL, or text that contains one).
    private func findLink(_ done: @escaping (String?) -> Void) {
        let providers = (extensionContext?.inputItems as? [NSExtensionItem] ?? []).flatMap { $0.attachments ?? [] }
        let url = kUTTypeURL as String, text = kUTTypePlainText as String
        if let p = providers.first(where: { $0.hasItemConformingToTypeIdentifier(url) }) {
            p.loadItem(forTypeIdentifier: url, options: nil) { item, _ in
                let link = (item as? URL)?.absoluteString
                done(link?.hasPrefix("http") == true ? link : nil)
            }
        } else if let p = providers.first(where: { $0.hasItemConformingToTypeIdentifier(text) }) {
            p.loadItem(forTypeIdentifier: text, options: nil) { item, _ in
                done(Self.firstLink(in: item as? String ?? ""))
            }
        } else {
            done(nil)
        }
    }

    static func firstLink(in text: String) -> String? {
        guard let range = text.range(of: #"https?://\S+"#, options: .regularExpression) else { return nil }
        return String(text[range]).trimmingCharacters(in: CharacterSet(charactersIn: ".,)"))
    }

    private func open(_ link: String?) {
        guard let link else {
            return finish(message: "There's no web link in what you shared.")
        }
        var parts = URLComponents()
        parts.scheme = "samdownloader"
        parts.host = "download"
        parts.queryItems = [URLQueryItem(name: "url", value: link)]
        if let appURL = parts.url, openApp(appURL) {
            extensionContext?.completeRequest(returningItems: nil)
        } else {
            // Couldn't switch apps: keep the link so the Paste button picks it up.
            UIPasteboard.general.string = link
            finish(message: "Link copied. Open SamDownloader and tap Paste.")
        }
    }

    /// Share extensions can't open apps directly. The app object is in the responder chain
    /// (iOS 13 to 18); its openURL:options:completionHandler: is called through the runtime
    /// because extensions may only be built against extension-safe APIs.
    private func openApp(_ url: URL) -> Bool {
        typealias OpenURL = @convention(c) (AnyObject, Selector, NSURL, NSDictionary, AnyObject?) -> Void
        let selector = NSSelectorFromString("openURL:options:completionHandler:")
        var responder: UIResponder? = self
        while let current = responder {
            if current !== self, current.responds(to: selector), NSStringFromClass(type(of: current)).contains("Application") {
                let open = unsafeBitCast(current.method(for: selector), to: OpenURL.self)
                open(current, selector, url as NSURL, NSDictionary(), nil)
                return true
            }
            responder = current.next
        }
        return false
    }

    private func finish(message: String) {
        let alert = UIAlertController(title: "SamDownloader", message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in
            self.extensionContext?.completeRequest(returningItems: nil)
        })
        present(alert, animated: true)
    }
}
