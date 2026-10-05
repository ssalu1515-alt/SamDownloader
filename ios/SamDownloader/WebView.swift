import Photos
import UIKit
import WebKit

/// Shows SamDownloader's page and handles the buttons that need iOS itself:
/// paste, Save to Photos and Share. The page calls
/// `window.webkit.messageHandlers.samdl.postMessage({action, path})`.
enum WebView {
    static func make(url: URL, background: UIColor) -> WKWebView {
        let bridge = Bridge()
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true
        config.userContentController.add(bridge, name: "samdl")  // keeps the bridge alive
        let webView = WKWebView(frame: .zero, configuration: config)
        webView.isOpaque = false
        webView.backgroundColor = background
        webView.scrollView.backgroundColor = background
        bridge.webView = webView
        webView.load(URLRequest(url: url))
        return webView
    }

    final class Bridge: NSObject, WKScriptMessageHandler {
        weak var webView: WKWebView?

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any], let action = body["action"] as? String else { return }
            let path = body["path"] as? String
            switch action {
            case "paste":
                reply("samdlPasted", UIPasteboard.general.string ?? "")
            case "save":
                if let path { saveToPhotos(URL(fileURLWithPath: path)) }
            case "share":
                if let path { share(URL(fileURLWithPath: path)) }
            default:
                break
            }
        }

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
            PHPhotoLibrary.shared().performChanges({
                PHAssetCreationRequest.creationRequestForAssetFromVideo(atFileURL: file)
            }) { ok, error in
                self.reply("samdlNotice", ok ? "Saved to Photos." : "Couldn't save to Photos: \(error?.localizedDescription ?? "unknown error")")
            }
        }

        private func share(_ file: URL) {
            DispatchQueue.main.async {
                guard let webView = self.webView,
                      let root = webView.window?.rootViewController else { return }
                let sheet = UIActivityViewController(activityItems: [file], applicationActivities: nil)
                sheet.popoverPresentationController?.sourceView = webView  // iPad
                sheet.popoverPresentationController?.sourceRect = CGRect(x: webView.bounds.midX, y: webView.bounds.midY, width: 1, height: 1)
                (root.presentedViewController ?? root).present(sheet, animated: true)
            }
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
