import AVFoundation
import Foundation

/// Runs SamDownloader's Python engine (the same app.py as the desktop versions) on a
/// background thread, serving the UI and API on 127.0.0.1.
enum PythonHost {
    static let port = 8790
    static var baseURL: URL { URL(string: "http://127.0.0.1:\(port)")! }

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

    /// Waits until the local server answers (first launch unpacks Python, a few seconds).
    static func waitUntilReady(timeout: TimeInterval = 90) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        let url = baseURL.appendingPathComponent("api/accounts")
        while Date() < deadline {
            if let (_, response) = try? await URLSession.shared.data(from: url),
               (response as? HTTPURLResponse)?.statusCode == 200 {
                return true
            }
            try? await Task.sleep(nanoseconds: 300_000_000)
        }
        return false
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
    private final class Result: @unchecked Sendable { var ok = false }

    /// Blocking; called from Python's download thread, never the main thread.
    static func merge(video: URL, audio: URL, output: URL) -> Bool {
        let result = Result()
        let done = DispatchSemaphore(value: 0)
        Task.detached {
            result.ok = await mergeAsync(video: video, audio: audio, output: output)
            done.signal()
        }
        done.wait()
        return result.ok
    }

    private static func mergeAsync(video: URL, audio: URL, output: URL) async -> Bool {
        do {
            let videoAsset = AVURLAsset(url: video)
            let audioAsset = AVURLAsset(url: audio)
            guard let videoTrack = try await videoAsset.loadTracks(withMediaType: .video).first,
                  let audioTrack = try await audioAsset.loadTracks(withMediaType: .audio).first else {
                NSLog("SamDownloader merge: missing video or audio track")
                return false
            }
            let videoDuration = try await videoAsset.load(.duration)
            let audioDuration = try await audioAsset.load(.duration)

            let composition = AVMutableComposition()
            guard let v = composition.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid),
                  let a = composition.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) else {
                return false
            }
            try v.insertTimeRange(CMTimeRange(start: .zero, duration: videoDuration), of: videoTrack, at: .zero)
            v.preferredTransform = try await videoTrack.load(.preferredTransform)
            try a.insertTimeRange(CMTimeRange(start: .zero, duration: min(videoDuration, audioDuration)), of: audioTrack, at: .zero)

            try? FileManager.default.removeItem(at: output)
            guard let export = AVAssetExportSession(asset: composition, presetName: AVAssetExportPresetPassthrough) else {
                return false
            }
            export.outputURL = output
            export.outputFileType = .mp4
            export.shouldOptimizeForNetworkUse = true
            await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
                export.exportAsynchronously { continuation.resume() }
            }
            if export.status != .completed {
                NSLog("SamDownloader merge failed: \(String(describing: export.error))")
            }
            return export.status == .completed
        } catch {
            NSLog("SamDownloader merge error: \(error)")
            return false
        }
    }
}
