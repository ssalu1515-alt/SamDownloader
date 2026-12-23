package com.samdownloader.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.ContextCompat
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import com.yausername.youtubedl_android.mapper.VideoFormat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/** A download choice: kind is "mp4" or "mp3"; key is "best", a resolution like "1080", or "mp3". */
data class QualityOption(val key: String, val kind: String, val label: String, val hd: Boolean, val sizeBytes: Long)

data class VideoDetails(
    val title: String,
    val thumbnail: String?,
    val duration: Int,
    val uploader: String,
    val site: String,
    val maxResolution: Int,
    val options: List<QualityOption>,
    val defaultKey: String,
    /** What actually gets downloaded: for a Spotify link, its YouTube match. */
    val downloadUrl: String,
    val note: String? = null,
    /** File name to use instead of the site's title (e.g. "Alpha - Official Trailer"). */
    val saveName: String? = null,
    /** An Instagram photo post: its photos (and videos), downloaded as they are ("photo" choice). */
    val media: List<Instagram.Media> = emptyList(),
)

/** A message meant for the user as-is (no friendlyError rewriting); action is e.g. "login:telegram". */
class UserFacingException(message: String, val action: String? = null) : Exception(message)

enum class Phase { IDLE, DOWNLOADING, PROCESSING, DONE, ERROR }

data class DownloadState(
    val phase: Phase = Phase.IDLE,
    val title: String = "",
    val percent: Float = 0f,
    val etaSeconds: Long = 0,
    val saved: MediaSaver.Saved? = null,
    val error: String? = null,
    /** How many files were saved (an Instagram post can hold several photos). */
    val count: Int = 1,
) {
    val running get() = phase == Phase.DOWNLOADING || phase == Phase.PROCESSING
}

/** Wraps yt-dlp (Python + FFmpeg + QuickJS bundled by youtubedl-android). */
object Engine {
    private const val PROCESS_ID = "sam-download"
    private const val UPDATE_INTERVAL_MS = 24 * 60 * 60 * 1000L

    private val videoQualities = listOf(2160, 1440, 1080, 720, 480, 360)
    private const val DEFAULT_QUALITY = 1080

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    val ready = MutableStateFlow(false)
    val initError = MutableStateFlow<String?>(null)
    val download = MutableStateFlow(DownloadState())

    fun init(ctx: Context) = scope.launch {
        try {
            YoutubeDL.getInstance().init(ctx)
            FFmpeg.getInstance().init(ctx)
        } catch (e: Exception) {
            initError.value = "Could not start the download engine: ${e.message}"
            return@launch
        }
        // Sites change constantly; refresh yt-dlp at most once a day.
        val prefs = ctx.getSharedPreferences("engine", Context.MODE_PRIVATE)
        if (System.currentTimeMillis() - prefs.getLong("last_update", 0) > UPDATE_INTERVAL_MS) {
            runCatching { YoutubeDL.getInstance().updateYoutubeDL(ctx, YoutubeDL.UpdateChannel.STABLE) }
                .onSuccess { prefs.edit().putLong("last_update", System.currentTimeMillis()).apply() }
        }
        ready.value = true
    }

    private fun baseRequest(url: String, cookies: File?) = YoutubeDLRequest(url).apply {
        addOption("--no-playlist")
        cookies?.let { addOption("--cookies", it.absolutePath) }
        Instagram.storyShortcode(url)?.let { addOption("--match-filter", "id=$it") } // one story of a highlight
    }

    /**
     * Speed: YouTube sometimes throttles a session to ~25 KB/s. Below 300 KB/s yt-dlp
     * fetches fresh links; 5 MB range requests also dodge the throttle. Fragmented
     * streams (Facebook, X, Instagram...) download 4 pieces at a time.
     */
    private fun YoutubeDLRequest.addSpeedOptions() {
        addOption("--throttled-rate", "300K")
        addOption("--http-chunk-size", "5M")
        addOption("-N", "4")
        addOption("--retries", "10")
        addOption("--fragment-retries", "10")
    }

    /**
     * Resolution is the smaller side (a vertical 1080x1920 TikTok is 1080p). At equal
     * resolution H.264/AAC is preferred so the MP4 plays on every phone and merging is a copy.
     */
    private fun YoutubeDLRequest.addQualityOptions(quality: String) {
        if (quality == "mp3") {
            addOption("-f", "bestaudio/best")
            addOption("-x")
            addOption("--audio-format", "mp3")
            addOption("--audio-quality", "0")
        } else {
            val res = quality.toIntOrNull()?.let { "res:$it" } ?: "res"
            addOption("-f", "bestvideo*+bestaudio/best")
            addOption("-S", "$res,vcodec:h264,acodec:m4a")
            addOption("--merge-output-format", "mp4")
        }
    }

    private fun VideoFormat.resolution() = if (width > 0 && height > 0) minOf(width, height) else height
    private fun VideoFormat.hasVideo() = vcodec != null && vcodec != "none" || (vcodec == null && height > 0)
    private fun VideoFormat.hasAudio() = acodec != null && acodec != "none"
    private fun VideoFormat.size(duration: Int): Long = when {
        fileSize > 0 -> fileSize
        fileSizeApproximate > 0 -> fileSizeApproximate
        tbr > 0 && duration > 0 -> tbr * 1000L / 8 * duration
        else -> 0
    }

    /** Mirrors the -S sort above to estimate what each choice downloads. */
    private fun buildOptions(formats: List<VideoFormat>, duration: Int): Pair<List<QualityOption>, Int> {
        val video = formats.filter { it.hasVideo() && it.resolution() > 0 }
        val top = video.maxOfOrNull { it.resolution() } ?: 0
        val bestAudio = formats.filter { it.hasAudio() && !it.hasVideo() }
            .maxWithOrNull(compareBy<VideoFormat>({ it.acodec?.startsWith("mp4a") == true }, { it.abr }))

        fun pick(limit: Int?): VideoFormat? = video
            .filter { limit == null || it.resolution() <= limit }
            .maxWithOrNull(
                compareBy<VideoFormat>(
                    { it.resolution() },
                    { it.vcodec?.startsWith("avc1") == true },
                    { it.manifestUrl == null }, // yt-dlp prefers direct files over HLS playlists
                    { it.tbr },
                ),
            )

        val options = mutableListOf<QualityOption>()
        val keys = listOf<Int?>(null) + videoQualities.filter { it < top * 0.95 }
        for (limit in if (top > 0) keys else listOf(null)) {
            val v = pick(limit)
            val res = v?.resolution() ?: 0
            val label = if (res > 0) "${res}p" else "Best"
            if (options.any { it.label == label }) continue
            val size = (v?.size(duration) ?: 0) + if (v != null && !v.hasAudio()) bestAudio?.size(duration) ?: 0 else 0
            options += QualityOption(limit?.toString() ?: "best", "mp4", label, res >= 720, size)
        }
        // MP3 is converted at 320 kbps, so its size depends only on length.
        options += QualityOption("mp3", "mp3", "MP3 Audio", false, if (duration > 0) 40_000L * duration else 0)
        return options to top
    }

    /** Must be called on the main thread (reads WebView cookies). */
    suspend fun details(ctx: Context, url: String): VideoDetails {
        val host = Uri.parse(url).host.orEmpty().lowercase().removePrefix("www.")
        fun on(domains: List<String>) = domains.any { host == it || host.endsWith(".$it") }
        val trailer = on(trailerSites)
        if (on(drmSites) && !trailer) throw UserFacingException(DRM_MESSAGE)
        val cookies = Cookies.export(ctx)
        ready.first { it }
        if (Telegram.isLink(url)) return telegramDetails(ctx, url, cookies)
        return withContext(Dispatchers.IO) {
            val url = Instagram.resolve(url) // Instagram's share links -> the post / story
            val spotify = Spotify.track(url)
            val netflix = if (trailer) {
                runCatching { Netflix.trailer(url) }.getOrNull() ?: throw UserFacingException(DRM_MESSAGE)
            } else null
            val target = netflix?.videoUrl ?: spotify?.let { findOnYoutube(it, cookies) } ?: url
            val v = try {
                YoutubeDL.getInstance().getInfo(baseRequest(target, cookies))
            } catch (e: Exception) {
                if (trailer) throw UserFacingException(DRM_MESSAGE)
                if (Instagram.isPhotoPostError(e, target)) return@withContext photoDetails(target, cookies)
                throw e
            }
            val (rawOptions, top) = buildOptions(v.formats.orEmpty(), v.duration)
            val options = if (trailer) rawOptions.map { if (it.label == "Best") it.copy(label = "Trailer") else it } else rawOptions
            val mp4 = options.filter { it.kind == "mp4" }
            val trailerTitle = netflix?.let { "${it.name} - Official Trailer" }
            VideoDetails(
                title = trailerTitle ?: spotify?.let { "${it.artists.joinToString()} - ${it.name}" } ?: v.title ?: "Video",
                saveName = trailerTitle,
                thumbnail = netflix?.image ?: spotify?.cover ?: v.thumbnail,
                duration = v.duration,
                uploader = v.uploader.orEmpty(),
                site = if (netflix != null) "Netflix" else v.extractorKey.orEmpty(),
                maxResolution = top,
                options = options,
                defaultKey = if (spotify != null) "mp3"
                else (mp4.firstOrNull { it.label == "${DEFAULT_QUALITY}p" } ?: mp4.firstOrNull())?.key ?: "mp3",
                downloadUrl = target,
                note = spotify?.let {
                    "Spotify songs are copy-protected, so SamDownloader found the same song on YouTube: " +
                        "\"${v.title}\" by ${v.uploader}."
                } ?: if (trailer) {
                    "Netflix movies and episodes are copy-protected (DRM), so they can't be downloaded. " +
                        "This is the official trailer Netflix shares publicly."
                } else null,
            )
        }
    }

    /** An Instagram post made of photos (one, or a carousel): the "photo" choice saves them all. */
    private fun photoDetails(url: String, cookies: File?): VideoDetails {
        val post = Instagram.post(url, cookies)
        if (post.media.isEmpty()) throw UserFacingException("No photo or video was found in this post.")
        return VideoDetails(
            title = post.title, thumbnail = post.media.firstOrNull { it.isPhoto }?.url, duration = 0,
            uploader = post.uploader, site = "Instagram", maxResolution = 0,
            options = listOf(QualityOption("photo", "photo", Instagram.label(post.media), false, 0)),
            defaultKey = "photo", downloadUrl = url, saveName = "${post.title} [${post.id}]", media = post.media,
        )
    }

    /**
     * Telegram: logged in, through the user's account (any post they can see); otherwise
     * yt-dlp reads Telegram's website, which hides many posts.
     */
    private suspend fun telegramDetails(ctx: Context, url: String, cookies: File?): VideoDetails {
        if (!Telegram.isPost(url)) throw UserFacingException(Telegram.NOT_A_POST)
        if (Telegram.signedIn(ctx)) {
            try {
                return Telegram.details(ctx, url)
            } catch (e: Telegram.Error) {
                throw UserFacingException(e.message.orEmpty(), e.action)
            }
        }
        val v = withContext(Dispatchers.IO) { runCatching { YoutubeDL.getInstance().getInfo(baseRequest(url, cookies)) }.getOrNull() }
        if (v == null || (v.formats.isNullOrEmpty() && v.url.isNullOrEmpty())) {
            throw UserFacingException(Telegram.HIDDEN_MESSAGE, Telegram.LOGIN_ACTION)
        }
        val (options, top) = buildOptions(v.formats.orEmpty(), v.duration)
        val mp4 = options.filter { it.kind == "mp4" }
        return VideoDetails(
            title = v.title ?: "Telegram video", thumbnail = v.thumbnail, duration = v.duration,
            uploader = v.uploader.orEmpty(), site = "Telegram", maxResolution = top, options = options,
            defaultKey = (mp4.firstOrNull { it.label == "${DEFAULT_QUALITY}p" } ?: mp4.firstOrNull())?.key ?: "mp3",
            downloadUrl = url,
        )
    }

    // Streaming services whose catalogue is DRM-protected. Without this check yt-dlp's
    // generic extractor may grab an unrelated trailer from the page.
    /** DRM sites whose title pages also carry the official trailer as a plain MP4 (og:video). */
    private val trailerSites = listOf("netflix.com")
    private val drmSites = listOf(
        "netflix.com", "disneyplus.com", "primevideo.com", "hulu.com", "max.com", "hbomax.com",
        "music.apple.com", "tv.apple.com", "hotstar.com", "jiocinema.com", "zee5.com", "sonyliv.com",
        "peacocktv.com", "paramountplus.com", "crunchyroll.com", "deezer.com", "tidal.com",
    )
    private const val DRM_MESSAGE = "This site protects its videos with DRM (copy protection), so they can't be " +
        "downloaded. Netflix, Disney+, Prime Video and Apple Music work this way."

    /** Best YouTube match for a Spotify song: official "Topic" uploads and matching length win. */
    private fun findOnYoutube(track: Spotify.Track, cookies: File?): String {
        val query = "${track.artists.joinToString()} - ${track.name}"
        val req = baseRequest("ytsearch5:$query", cookies).apply {
            addOption("--flat-playlist")
            addOption("-J")
        }
        val entries = JSONObject(YoutubeDL.getInstance().execute(req).out).optJSONArray("entries")
            ?: throw UserFacingException("Couldn't find \"$query\" on YouTube.")
        var best: JSONObject? = null
        var bestScore = Double.NEGATIVE_INFINITY
        for (i in 0 until entries.length()) {
            val e = entries.optJSONObject(i) ?: continue
            var score = -i.toDouble() // YouTube's own ranking
            val duration = e.optDouble("duration", 0.0)
            if (track.durationSeconds > 0 && duration > 0) {
                val diff = kotlin.math.abs(duration - track.durationSeconds)
                score += if (diff <= 3) 5 else if (diff <= 10) 2 else -5
            }
            if (e.optString("channel").endsWith("- Topic")) score += 3 // auto-generated official audio
            if (score > bestScore) { bestScore = score; best = e }
        }
        val pick = best ?: throw UserFacingException("Couldn't find \"$query\" on YouTube.")
        return pick.optString("url").ifBlank { "https://www.youtube.com/watch?v=${pick.optString("id")}" }
    }

    /** Must be called on the main thread. */
    fun start(
        ctx: Context, url: String, title: String, quality: String, saveName: String? = null, history: History.Meta? = null,
        media: List<Instagram.Media> = emptyList(),
    ) {
        if (download.value.running) return
        val app = ctx.applicationContext
        val cookies = Cookies.export(app)
        download.value = DownloadState(phase = Phase.DOWNLOADING, title = title)
        ContextCompat.startForegroundService(app, Intent(app, DownloadService::class.java))

        scope.launch {
            ready.first { it }
            val dir = File(app.cacheDir, "downloads").apply { deleteRecursively(); mkdirs() }
            try {
                if (quality.startsWith("tg:") || quality.startsWith("tg-mp3:")) {
                    var file = telegramDownload(app, url, quality.substringAfter(":"), dir)
                    if (quality.startsWith("tg-mp3:")) {
                        download.update { it.copy(phase = Phase.PROCESSING, percent = 100f) }
                        file = toMp3(app, file)
                    }
                    download.update { it.copy(phase = Phase.PROCESSING, percent = 100f) }
                    val saved = MediaSaver.save(app, file.name) { file.inputStream() }
                    runCatching { History.add(app, history, title, saved, file.length()) }
                    download.value = DownloadState(Phase.DONE, title, 100f, saved = saved)
                    return@launch
                }
                if (quality == "photo") { // an Instagram photo post
                    val items = media.ifEmpty { Instagram.post(url, cookies).media }
                    if (items.isEmpty()) throw UserFacingException("No photo or video was found in this post.")
                    val base = (saveName ?: title).replace(Regex("""[\\/:*?"<>|]+"""), " ").trim().take(100)
                    var first: MediaSaver.Saved? = null
                    var bytes = 0L
                    items.forEachIndexed { i, m ->
                        if (download.value.phase == Phase.IDLE) throw YoutubeDL.CanceledException()
                        val file = File(dir, base + (if (items.size > 1) " ${i + 1}" else "") + ".${m.ext}")
                        Instagram.download(m, file)
                        val saved = MediaSaver.save(app, file.name) { file.inputStream() }
                        if (first == null) first = saved
                        bytes += file.length()
                        file.delete()
                        download.update { it.copy(percent = (i + 1) * 100f / items.size) }
                    }
                    runCatching { History.add(app, history, title, first!!, bytes) }
                    download.value = DownloadState(Phase.DONE, title, 100f, saved = first, count = items.size)
                    return@launch
                }
                val req = baseRequest(url, cookies).apply {
                    addOption("--no-mtime")
                    val base = saveName?.replace(Regex("""[\\/:*?"<>|]+"""), " ")?.trim()?.take(100)?.replace("%", "%%")
                        ?: "%(title).100B [%(id)s]"
                    addOption("-o", "${dir.absolutePath}/$base.%(ext)s")
                    addSpeedOptions()
                    addQualityOptions(quality)
                }
                // yt-dlp reports video and audio separately (each 0-100%), announced as
                // "Downloading 1 format(s): 137+140". Show one bar: video fills to 85%,
                // the much smaller audio part the rest.
                var twoParts = false
                var part = 0
                var lastProgress = 0f
                YoutubeDL.getInstance().execute(req, PROCESS_ID) { progress, eta, line ->
                    if ("format(s):" in line) twoParts = "+" in line.substringAfter("format(s):")
                    if (line.startsWith("[download] Destination:")) part++
                    val post = line.contains("[Merger]") || line.contains("[ExtractAudio]") ||
                        line.contains("[FixupM3u8]") || line.contains("[VideoConvertor]")
                    if (progress >= 0) lastProgress = progress
                    val overall = when {
                        !twoParts -> lastProgress
                        part <= 1 -> lastProgress * 0.85f
                        else -> 85f + lastProgress * 0.15f
                    }
                    download.update {
                        it.copy(
                            phase = if (post) Phase.PROCESSING else Phase.DOWNLOADING,
                            percent = maxOf(it.percent, minOf(overall, 99.9f)),
                            etaSeconds = eta,
                        )
                    }
                }
                val file = dir.listFiles()
                    ?.filter { it.isFile && !it.name.endsWith(".part") && !it.name.endsWith(".ytdl") }
                    ?.maxByOrNull { it.length() }
                    ?: error("Nothing was downloaded")
                download.update { it.copy(phase = Phase.PROCESSING, percent = 100f) }
                val saved = MediaSaver.save(app, file.name) { file.inputStream() }
                runCatching { History.add(app, history, title, saved, file.length()) }
                download.value = DownloadState(Phase.DONE, title, 100f, saved = saved)
            } catch (e: YoutubeDL.CanceledException) {
                download.value = DownloadState()
            } catch (e: UserFacingException) {
                download.value = if (download.value.phase == Phase.IDLE) DownloadState()
                else DownloadState(Phase.ERROR, title, error = e.message)
            } catch (e: Telegram.Error) {
                download.value = if (e.cancelled || download.value.phase == Phase.IDLE) DownloadState()
                else DownloadState(Phase.ERROR, title, error = e.message)
            } catch (e: Exception) {
                download.value = if (download.value.phase == Phase.IDLE) DownloadState()
                else DownloadState(Phase.ERROR, title, error = friendlyError(e))
            } finally {
                dir.deleteRecursively()
            }
        }
    }

    fun cancel() {
        download.value = DownloadState()
        YoutubeDL.getInstance().destroyProcessById(PROCESS_ID)
        Telegram.abortDownloads()
    }

    private suspend fun telegramDownload(ctx: Context, url: String, key: String, dir: File): File {
        val start = System.currentTimeMillis()
        return Telegram.download(ctx, url, key, dir) { done, total ->
            val seconds = (System.currentTimeMillis() - start) / 1000.0
            val speed = if (seconds > 0) done / seconds else 0.0
            download.update {
                it.copy(
                    phase = Phase.DOWNLOADING,
                    percent = maxOf(it.percent, if (total > 0) minOf(done * 100f / total, 99.9f) else 0f),
                    etaSeconds = if (speed > 0 && total > done) ((total - done) / speed).toLong() else 0,
                )
            }
        }
    }

    /** MP3 from a downloaded video, with the FFmpeg that youtubedl-android bundles. */
    private fun toMp3(ctx: Context, video: File): File {
        val out = File(video.parentFile, video.nameWithoutExtension + ".mp3")
        val ff = File(ctx.noBackupFilesDir, "youtubedl-android/packages/ffmpeg/usr/lib")
        val py = File(ctx.noBackupFilesDir, "youtubedl-android/packages/python/usr/lib")
        val pb = ProcessBuilder(
            File(ctx.applicationInfo.nativeLibraryDir, "libffmpeg.so").absolutePath,
            "-y", "-v", "error", "-i", video.absolutePath, "-vn", "-c:a", "libmp3lame", "-b:a", "320k", out.absolutePath,
        ).redirectErrorStream(true)
        pb.environment()["LD_LIBRARY_PATH"] = "$ff:$py"
        val p = pb.start()
        val log = p.inputStream.bufferedReader().readText()
        video.delete()
        if (p.waitFor() != 0 || !out.exists()) {
            throw UserFacingException(if ("does not contain any stream" in log || "matches no streams" in log)
                "This video has no sound to turn into MP3." else "Couldn't make the MP3 file.")
        }
        return out
    }

    fun clearResult() {
        if (!download.value.running) download.value = DownloadState()
    }

    fun friendlyError(e: Throwable): String {
        if (e is UserFacingException) return e.message.orEmpty()
        val msg = (e.message ?: e.toString()).lines()
            .lastOrNull { it.contains("ERROR") } ?: e.message ?: "Unknown error"
        val low = msg.lowercase()
        val botCheck = "not a bot" in low || "confirm you" in low || "confirm that you" in low
        val site = Regex("""\[([a-z]+)""", RegexOption.IGNORE_CASE).find(msg)?.groupValues?.get(1)?.lowercase()
        return when {
            // YouTube's anti-bot check, shown to connections that download a lot. yt-dlp starts its
            // errors with the site, e.g. "ERROR: [youtube] abc: Sign in to confirm you're not a bot".
            botCheck && site == "youtube" ->
                "YouTube is asking to confirm you're not a bot (this happens on connections that download a lot). " +
                    "Log in to YouTube in the Accounts tab, or switch between Wi-Fi and mobile data and try again."
            botCheck ->
                "${siteName(site)} wants to check that you're not a robot. Log in to it in the Accounts tab and try again, " +
                    "or wait a while."
            "there is no video in this post" in low || "no video formats found" in low ->
                "This post has no video. Tap Get Video again to download its photos."
            "empty media response" in low ->
                "Instagram didn't show this post. If it's private, log in to Instagram in the Accounts tab and try again."
            "unsupported url" in low -> "This link isn't supported. Copy the full post/video link and try again."
            "login" in low || "cookies" in low || "private" in low || "rate-limit" in low ->
                "This video needs you to be logged in. Open the Accounts tab, log in to the site, then try again."
            "404" in low || "not found" in low -> "Video not found. The link may be wrong, deleted, or expired."
            "unable to download webpage" in low || "resolve host" in low || "network" in low ->
                "Network error - check your internet connection."
            else -> msg.replace("ERROR: ", "").take(300)
        }
    }

    private fun siteName(extractor: String?) = when (extractor) {
        null, "generic" -> "This site"
        "instagram" -> "Instagram"
        "facebook" -> "Facebook"
        "tiktok" -> "TikTok"
        "twitter" -> "X"
        else -> extractor.replaceFirstChar { it.uppercase() }
    }
}
