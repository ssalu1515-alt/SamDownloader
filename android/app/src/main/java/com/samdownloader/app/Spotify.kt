package com.samdownloader.app

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * Spotify audio is DRM-protected and can't be downloaded. Instead the song's name and
 * artist are read from Spotify's public embed page and the same song is found on YouTube.
 */
object Spotify {
    data class Track(val name: String, val artists: List<String>, val durationSeconds: Double, val cover: String?)

    private val linkRegex =
        Regex("""open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist|episode|show|artist)/([A-Za-z0-9]+)""")
    private val nextData = Regex("""<script id="__NEXT_DATA__" type="application/json">(.*?)</script>""", RegexOption.DOT_MATCHES_ALL)

    /** Returns null when [url] isn't a Spotify link. Call off the main thread. */
    fun track(url: String): Track? {
        val (kind, id) = linkRegex.find(url)?.destructured ?: return null
        if (kind != "track") {
            throw UserFacingException(
                "Only single Spotify songs are supported. Open the song in Spotify, tap Share → Copy Song Link, and paste that.",
            )
        }
        try {
            val conn = URL("https://open.spotify.com/embed/track/$id").openConnection() as HttpURLConnection
            conn.setRequestProperty(
                "User-Agent",
                "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Mobile Safari/537.36",
            )
            conn.connectTimeout = 15_000
            conn.readTimeout = 15_000
            val html = conn.inputStream.bufferedReader().use { it.readText() }
            val entity = JSONObject(nextData.find(html)!!.groupValues[1])
                .getJSONObject("props").getJSONObject("pageProps")
                .getJSONObject("state").getJSONObject("data").getJSONObject("entity")
            val artists = entity.optJSONArray("artists")?.let { a -> List(a.length()) { a.getJSONObject(it).getString("name") } }.orEmpty()
            val images = entity.optJSONObject("visualIdentity")?.optJSONArray("image")
            val cover = images?.let { arr ->
                (0 until arr.length()).map { arr.getJSONObject(it) }.maxByOrNull { it.optInt("maxWidth") }?.optString("url")
            }
            return Track(entity.getString("name"), artists, entity.optDouble("duration", 0.0) / 1000, cover)
        } catch (e: Exception) {
            throw UserFacingException("Couldn't read this Spotify song. Check the link and your internet connection.")
        }
    }
}
