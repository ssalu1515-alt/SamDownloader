package com.samdownloader.app

import java.net.HttpURLConnection
import java.net.URL

/**
 * Netflix movies and episodes are DRM-protected, but each title page publishes the official
 * trailer as a plain MP4 in its og:video tag (used for link previews). This reads that tag.
 */
object Netflix {
    data class Trailer(val name: String, val videoUrl: String, val image: String?)

    private fun meta(html: String, property: String): String? =
        Regex("""<meta[^>]+property="$property"[^>]+content="([^"]*)"""").find(html)?.groupValues?.get(1)
            ?.replace("&amp;", "&")?.replace("&quot;", "\"")?.replace("&#39;", "'")

    /** Returns null when the page has no trailer. Call off the main thread. */
    fun trailer(pageUrl: String): Trailer? {
        val conn = URL(pageUrl).openConnection() as HttpURLConnection
        // The desktop page carries the og:video tag.
        conn.setRequestProperty(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36",
        )
        conn.setRequestProperty("Accept-Language", "en-US,en;q=0.8")
        conn.connectTimeout = 15_000
        conn.readTimeout = 15_000
        val html = conn.inputStream.bufferedReader().use { it.readText() }
        val video = meta(html, "og:video:secure_url") ?: meta(html, "og:video") ?: return null
        // "Watch Alpha | Netflix" -> "Alpha"
        val name = (meta(html, "og:title") ?: "").replace(Regex("""^Watch\s+|\s*\|.*$"""), "").trim().ifBlank { "Netflix" }
        return Trailer(name, video, meta(html, "og:image"))
    }
}
