package com.samdownloader.app

import android.net.Uri
import android.util.Base64
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.math.BigInteger
import java.net.HttpURLConnection
import java.net.URL

/**
 * Instagram's Share button gives links yt-dlp doesn't know (instagram.com/share/..., and
 * instagram.com/s/... for story highlights), and photo posts make yt-dlp stop with
 * "There is no video in this post": their photos are downloaded straight from Instagram.
 */
object Instagram {
    /** One photo or video of a post, downloaded as-is. */
    data class Media(val url: String, val ext: String, val isPhoto: Boolean)

    private const val ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    private const val BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    private val itemRe = Regex("""instagram\.com/(?:[^/?#]+/)?(?:p|reels?|tv|stories)/""", RegexOption.IGNORE_CASE)

    fun isLink(url: String): Boolean {
        val host = Uri.parse(url).host.orEmpty().lowercase()
        return host == "instagram.com" || host.endsWith(".instagram.com")
    }

    /** An address pasted without https:// (www.instagram.com/p/...). */
    private val noSchemeRe = Regex("""(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?/.*""", RegexOption.IGNORE_CASE)

    /** The link yt-dlp understands for an Instagram share link; other links only get a missing https://. Blocking. */
    fun resolve(link: String): String {
        val url = if (noSchemeRe.matches(link)) "https://$link" else link
        if (!isLink(url)) return url
        val uri = Uri.parse(url)
        val parts = uri.pathSegments
        if (parts.size >= 2 && parts[0] == "s") { // /s/<base64 of "highlight:<id>">?story_media_id=...
            val decoded = runCatching {
                String(Base64.decode(parts[1], Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP))
            }.getOrNull() ?: return url
            val id = decoded.substringAfter("highlight:", "")
            if (id.isEmpty() || !id.all { it.isDigit() }) return url
            val media = uri.getQueryParameter("story_media_id")?.substringBefore('_')?.takeIf { s -> s.all { it.isDigit() } }
            return "https://www.instagram.com/stories/highlights/$id/" + (media?.let { "?story_media_id=$it" } ?: "")
        }
        if (parts.firstOrNull() != "share") return url
        var current = url
        repeat(6) {
            val conn = runCatching { URL(current).openConnection() as HttpURLConnection }.getOrNull() ?: return url
            try {
                conn.instanceFollowRedirects = false
                conn.connectTimeout = 15_000
                conn.readTimeout = 15_000
                conn.setRequestProperty("User-Agent", BROWSER_UA)
                val code = conn.responseCode
                val location = conn.getHeaderField("Location")
                if (code in 300..399 && location != null) {
                    current = URL(URL(current), location).toString()
                    val next = Uri.parse(current).getQueryParameter("next")
                    if ("/accounts/login" in current && next != null) { // login wall: the post is in ?next=
                        return URL(URL("https://www.instagram.com"), next).toString()
                    }
                    if (itemRe.containsMatchIn(current)) return current
                    return@repeat
                }
                if (code != 200) return current
                val page = conn.inputStream.bufferedReader().use { it.readText() }
                val canonical = Regex("""<link rel="canonical" href="([^"]+)"""").find(page)?.groupValues?.get(1)
                    ?: Regex("""property="og:url" content="([^"]+)"""").find(page)?.groupValues?.get(1)
                return if (canonical != null && itemRe.containsMatchIn(canonical)) canonical else current
            } catch (e: Exception) {
                return url // offline etc.: yt-dlp reports it
            } finally {
                conn.disconnect()
            }
        }
        return current
    }

    /** For a highlight link that points at one story: that story's id as yt-dlp names it. */
    fun storyShortcode(url: String): String? {
        val pk = Regex("""instagram\.com/stories/highlights/\d+/?\?story_media_id=(\d+)""").find(url)
            ?.groupValues?.get(1) ?: return null
        var n = BigInteger(pk)
        val sixtyFour = BigInteger.valueOf(64)
        val out = StringBuilder()
        while (n.signum() > 0) {
            val (q, r) = n.divideAndRemainder(sixtyFour).let { it[0] to it[1] }
            out.insert(0, ALPHABET[r.toInt()])
            n = q
        }
        return out.toString().ifEmpty { null }
    }

    fun isPhotoPostError(e: Throwable, url: String): Boolean {
        val low = (e.message ?: "").lowercase()
        return isLink(url) && ("there is no video in this post" in low || "no video formats found" in low)
    }

    data class Post(val title: String, val uploader: String, val id: String, val media: List<Media>)

    /** The photos (and videos among them) of a post yt-dlp found no video in. Blocking. */
    fun post(url: String, cookies: File?): Post {
        val req = YoutubeDLRequest(url).apply {
            cookies?.let { addOption("--cookies", it.absolutePath) }
            storyShortcode(url)?.let { addOption("--match-filter", "id=$it") }
            addOption("--ignore-no-formats-error")
            addOption("-J")
        }
        val data = JSONObject(YoutubeDL.getInstance().execute(req).out)
        val items = if (data.optString("_type") == "playlist") data.optJSONArray("entries") ?: JSONArray()
        else JSONArray().put(data)
        val media = mutableListOf<Media>()
        for (i in 0 until items.length()) {
            val item = items.optJSONObject(i) ?: continue
            val video = bestVideo(item.optJSONArray("formats"))
            if (video != null) {
                media += Media(video, "mp4", false)
                continue
            }
            bestImage(item.optJSONArray("thumbnails"))?.let { img ->
                val ext = Uri.parse(img).lastPathSegment.orEmpty().substringAfterLast('.', "").lowercase()
                media += Media(img, if (ext in listOf("jpg", "jpeg", "png", "webp", "heic")) ext else "jpg", true)
            }
        }
        val channel = data.optString("channel").ifBlank { data.optString("uploader_id") }
        return Post(
            title = if (channel.isNotBlank()) "Post by $channel" else data.optString("title").ifBlank { "Instagram post" },
            uploader = data.optString("uploader").ifBlank { channel },
            id = data.optString("id").ifBlank { System.currentTimeMillis().toString() },
            media = media,
        )
    }

    /** A direct MP4 with sound (Instagram's own "video_versions"), not the split DASH parts. */
    private fun bestVideo(formats: JSONArray?): String? {
        formats ?: return null
        var best: JSONObject? = null
        for (i in 0 until formats.length()) {
            val f = formats.optJSONObject(i) ?: continue
            if (f.optString("url").isBlank() || f.has("manifest_url") || f.optString("format_id").startsWith("dash")) continue
            if (best == null || f.optInt("width") * f.optInt("height") > best.optInt("width") * best.optInt("height")) best = f
        }
        return best?.optString("url")
    }

    private fun bestImage(thumbs: JSONArray?): String? {
        thumbs ?: return null
        var best: String? = null
        var bestScore = -1L
        for (i in 0 until thumbs.length()) {
            val t = thumbs.optJSONObject(i) ?: continue
            val url = t.optString("url").ifBlank { null } ?: continue
            val w = t.optInt("width")
            val score = if (w > 0) w.toLong() * t.optInt("height", w) else {
                // Size is in the link (…stp=dst-jpg_s1080x1080…); no size means the original.
                Regex("""stp=[^&]*?_[ps](\d+)x(\d+)""").find(url)?.let { it.groupValues[1].toLong() * it.groupValues[2].toLong() }
                    ?: 100_000_000L
            }
            if (score > bestScore) { bestScore = score; best = url }
        }
        return best
    }

    fun label(media: List<Media>): String {
        val photos = media.count { it.isPhoto }
        return if (photos == media.size) (if (photos == 1) "Photo" else "$photos photos")
        else "${media.size} items ($photos photo${if (photos != 1) "s" else ""})"
    }

    /** Downloads one item into dir. Blocking. */
    fun download(m: Media, target: File) {
        val conn = URL(m.url).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 20_000
            conn.readTimeout = 60_000
            conn.setRequestProperty("User-Agent", BROWSER_UA)
            conn.setRequestProperty("Referer", "https://www.instagram.com/")
            if (conn.responseCode !in 200..299) error("Instagram answered ${conn.responseCode}")
            conn.inputStream.use { input -> target.outputStream().use { input.copyTo(it) } }
        } finally {
            conn.disconnect()
        }
    }
}
