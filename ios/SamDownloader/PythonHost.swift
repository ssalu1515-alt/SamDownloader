import AVFoundation
import Foundation

/// Runs SamDownloader's Python engine (the same app.py as the desktop versions) on a
/// background thread, serving the UI and API on 127.0.0.1.
enum PythonHost {
    static let port = 8790
    static var baseURL: URL { URL(string: "http://127.0.0.1:\(port)")! }
    /// Secret the engine requires on every command (app.py LOCAL_TOKEN), so other apps on the
    /// phone that reach 127.0.0.1 can't drive it. Tests pass a fixed one in the environment.
    static let token: String = ProcessInfo.processInfo.environment["SAMDL_LOCAL_TOKEN"]
        ?? (UUID().uuidString + UUID().uuidString).replacingOccurrences(of: "-", with: "")

    /// Downloads live in Documents so they show up in the Files app (On My iPhone ▸ SamDownloader).
    static let downloadsDir: URL = {
        let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("SamDownloader", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }()

    private static var started = false

    static func start() {
        guard !started, let resources = Bundle.main.resourcePath else { return }
        started = true

        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("SamDownloader", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)

        setenv("SAMDL_DOWNLOAD_DIR", downloadsDir.path, 1)
        setenv("SAMDL_DATA_DIR", support.path, 1)
        setenv("SSL_CERT_FILE", resources + "/app_packages/certifi/cacert.pem", 1)
        setenv("SAMDL_LOCAL_TOKEN", token, 1)
        // Python joins video + audio by calling back into Swift through this C pointer.
        let merger = unsafeBitCast(mergeCallback, to: UnsafeRawPointer.self)
        setenv("SAMDL_MERGE_FN", String(UInt(bitPattern: merger)), 1)

        let thread = Thread {
            let code = "import ios_main; ios_main.run(\(port))"
            let result = samdl_python_run(resources, code)
            NSLog("SamDownloader: Python engine stopped (code \(result))")
        }
        thread.name = "SamDownloader Python"
        thread.stackSize = 16 << 20  // yt-dlp's parsers need a large stack
        thread.start()
    }

    /// Calls back on the main thread once the local server answers (first launch unpacks
    /// Python, a few seconds), or with false after the timeout.
    static func waitUntilReady(timeout: TimeInterval = 90, _ done: @escaping (Bool) -> Void) {
        poll(url: baseURL.appendingPathComponent("api/accounts"), deadline: Date().addingTimeInterval(timeout), done)
    }

    private static func poll(url: URL, deadline: Date, _ done: @escaping (Bool) -> Void) {
        URLSession.shared.dataTask(with: url) { _, response, _ in
            DispatchQueue.main.async {
                if (response as? HTTPURLResponse)?.statusCode == 200 {
                    done(true)
                } else if Date() >= deadline {
                    done(false)
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { poll(url: url, deadline: deadline, done) }
                }
            }
        }.resume()
    }
}

/// C-callable entry point Python uses (see ios_merge in app.py). Returns 0 on success.
private let mergeCallback: @convention(c) (UnsafePointer<CChar>?, UnsafePointer<CChar>?, UnsafePointer<CChar>?) -> Int32 = {
    video, audio, output in
    guard let video, let audio, let output else { return 1 }
    let ok = Merger.merge(
        video: URL(fileURLWithPath: String(cString: video)),
        audio: URL(fileURLWithPath: String(cString: audio)),
        output: URL(fileURLWithPath: String(cString: output)))
    return ok ? 0 : 1
}

/// Joins a video-only and an audio-only file into one MP4 without re-encoding.
enum Merger {
    private struct Tracks {
        let video: AVAssetTrack, audio: AVAssetTrack
        let videoDuration: CMTime, audioDuration: CMTime
        let transform: CGAffineTransform
    }

    private final class Box<T>: @unchecked Sendable { var value: T? }

    /// Blocking; called from Python's download thread, never the main thread.
    static func merge(video: URL, audio: URL, output: URL) -> Bool {
        // Keep the assets in variables until the export ends: their tracks don't retain them.
        let videoAsset = AVURLAsset(url: video), audioAsset = AVURLAsset(url: audio)
        defer { withExtendedLifetime((videoAsset, audioAsset)) {} }
        guard let tracks = loadTracks(video: videoAsset, audio: audioAsset) else {
            NSLog("SamDownloader merge: missing video or audio track")
            return false
        }
        do {
            let composition = AVMutableComposition()
            guard let v = composition.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid),
                  let a = composition.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) else {
                return false
            }
            try v.insertTimeRange(CMTimeRange(start: .zero, duration: tracks.videoDuration), of: tracks.video, at: .zero)
            v.preferredTransform = tracks.transform
            try a.insertTimeRange(CMTimeRange(start: .zero, duration: min(tracks.videoDuration, tracks.audioDuration)),
                                  of: tracks.audio, at: .zero)

            try? FileManager.default.removeItem(at: output)
            guard let export = AVAssetExportSession(asset: composition, presetName: AVAssetExportPresetPassthrough) else {
                return false
            }
            export.outputURL = output
            export.outputFileType = .mp4
            export.shouldOptimizeForNetworkUse = true
            let done = DispatchSemaphore(value: 0)
            export.exportAsynchronously { done.signal() }
            done.wait()
            if export.status != .completed {
                NSLog("SamDownloader merge failed: \(String(describing: export.error))")
            }
            return export.status == .completed
        } catch {
            NSLog("SamDownloader merge error: \(error)")
            return false
        }
    }

    private static func loadTracks(video: AVURLAsset, audio: AVURLAsset) -> Tracks? {
        if #available(iOS 15, *) {
            let result = Box<Tracks>()
            let done = DispatchSemaphore(value: 0)
            Task.detached {
                result.value = try? await loadTracksAsync(video: video, audio: audio)
                done.signal()
            }
            done.wait()
            return result.value
        }
        // iOS 13-14: the older loading API.
        let keys = ["tracks", "duration"]
        for asset in [video, audio] {
            let done = DispatchSemaphore(value: 0)
            asset.loadValuesAsynchronously(forKeys: keys) { done.signal() }
            done.wait()
        }
        guard let v = video.tracks(withMediaType: .video).first,
              let a = audio.tracks(withMediaType: .audio).first else { return nil }
        return Tracks(video: v, audio: a, videoDuration: video.duration, audioDuration: audio.duration,
                      transform: v.preferredTransform)
    }

    @available(iOS 15, *)
    private static func loadTracksAsync(video: AVURLAsset, audio: AVURLAsset) async throws -> Tracks? {
        guard let v = try await video.loadTracks(withMediaType: .video).first,
              let a = try await audio.loadTracks(withMediaType: .audio).first else { return nil }
        return Tracks(video: v, audio: a,
                      videoDuration: try await video.load(.duration), audioDuration: try await audio.load(.duration),
                      transform: try await v.load(.preferredTransform))
    }
}
