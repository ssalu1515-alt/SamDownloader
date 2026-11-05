package com.samdownloader.app

import android.content.Context
import android.net.Uri
import android.provider.MediaStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID

/**
 * Download history: every finished download with its date and time, newest first, kept in the
 * app's private storage. A deleted file can be downloaded again from its link (History tab).
 */
object History {
    private const val MAX = 2000

    /** What the Download screen knows about a download when it starts. */
    data class Meta(val link: String, val title: String, val thumbnail: String?, val site: String, val qualityLabel: String)

    data class Entry(
        val id: String,
        val time: Long, // ms since 1970
        val link: String,
        val title: String,
        val thumbnail: String?,
        val site: String,
        val qualityLabel: String,
        val uri: String?,
        val mime: String?,
        val location: String?,
        val size: Long,
        val exists: Boolean = true,
    )

    private val _items = MutableStateFlow<List<Entry>>(emptyList())
    val items: StateFlow<List<Entry>> = _items
    private var loaded = false

    private fun file(ctx: Context) = File(ctx.filesDir, "history.json")

    @Synchronized
    private fun read(ctx: Context): List<Entry> = runCatching {
        val arr = JSONArray(file(ctx).readText())
        (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            Entry(
                id = o.getString("id"), time = o.getLong("time"), link = o.getString("link"),
                title = o.optString("title"), thumbnail = o.optString("thumbnail").ifBlank { null },
                site = o.optString("site"), qualityLabel = o.optString("quality_label"),
                uri = o.optString("uri").ifBlank { null }, mime = o.optString("mime").ifBlank { null },
                location = o.optString("location").ifBlank { null }, size = o.optLong("size"),
            )
        }
    }.getOrDefault(emptyList())

    @Synchronized
    private fun write(ctx: Context, list: List<Entry>) {
        val arr = JSONArray()
        list.take(MAX).forEach { e ->
            arr.put(JSONObject().apply {
                put("id", e.id); put("time", e.time); put("link", e.link); put("title", e.title)
                put("thumbnail", e.thumbnail ?: ""); put("site", e.site); put("quality_label", e.qualityLabel)
                put("uri", e.uri ?: ""); put("mime", e.mime ?: ""); put("location", e.location ?: ""); put("size", e.size)
            })
        }
        val tmp = File(ctx.filesDir, "history.json.tmp")
        tmp.writeText(arr.toString())
        tmp.renameTo(file(ctx))
    }

    /** Is the saved file still on the phone (not deleted from the Gallery / Files)? */
    private fun stillThere(ctx: Context, uri: String?): Boolean {
        if (uri == null) return false
        val u = Uri.parse(uri)
        if (u.scheme == "file") return File(u.path ?: return false).exists()
        return runCatching {
            ctx.contentResolver.query(u, arrayOf(MediaStore.MediaColumns._ID), null, null, null)?.use { it.count > 0 } ?: false
        }.getOrDefault(false)
    }

    /** Loads the history and checks which files still exist (call when the History tab opens). */
    suspend fun refresh(ctx: Context) = withContext(Dispatchers.IO) {
        loaded = true
        _items.value = read(ctx).map { it.copy(exists = stillThere(ctx, it.uri)) }
    }

    suspend fun add(ctx: Context, meta: Meta?, title: String, saved: MediaSaver.Saved, size: Long) = withContext(Dispatchers.IO) {
        val m = meta ?: Meta(link = "", title = title, thumbnail = null, site = "", qualityLabel = "")
        if (m.link.isBlank()) return@withContext // nothing to download again from
        val entry = Entry(
            id = UUID.randomUUID().toString(), time = System.currentTimeMillis(), link = m.link,
            title = m.title.ifBlank { title }, thumbnail = m.thumbnail?.takeIf { it.length < 300_000 },
            site = m.site, qualityLabel = m.qualityLabel, uri = saved.uri.toString(), mime = saved.mime,
            location = saved.location, size = size,
        )
        val list = listOf(entry) + read(ctx)
        write(ctx, list)
        if (loaded) _items.value = listOf(entry) + _items.value
    }

    suspend fun remove(ctx: Context, id: String) = withContext(Dispatchers.IO) {
        write(ctx, read(ctx).filterNot { it.id == id })
        _items.value = _items.value.filterNot { it.id == id }
    }

    suspend fun clear(ctx: Context) = withContext(Dispatchers.IO) {
        write(ctx, emptyList())
        _items.value = emptyList()
    }
}
