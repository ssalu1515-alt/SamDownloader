import SwiftUI

@main
struct SamDownloaderApp: App {
    init() {
        PythonHost.start()
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}

struct ContentView: View {
    enum Phase { case starting, ready, failed }
    @State private var state = Phase.starting

    private static let background = Color(red: 15 / 255, green: 16 / 255, blue: 32 / 255)

    var body: some View {
        ZStack {
            Self.background.ignoresSafeArea()
            switch state {
            case .ready:
                WebView(url: PythonHost.baseURL).ignoresSafeArea(edges: .bottom)
            case .starting:
                VStack(spacing: 14) {
                    ProgressView().tint(.white)
                    Text("Starting SamDownloader…").foregroundColor(.white.opacity(0.8))
                }
            case .failed:
                Text("SamDownloader couldn't start. Close the app and open it again.")
                    .foregroundColor(.white).multilineTextAlignment(.center).padding()
            }
        }
        .preferredColorScheme(.dark)
        .task {
            state = await PythonHost.waitUntilReady() ? .ready : .failed
        }
    }
}
