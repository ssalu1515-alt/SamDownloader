package com.samdownloader.app

import android.content.Context
import android.net.Uri
import android.util.Log
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.BufferedWriter
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread

/**
 * Telegram downloads through the user's own Telegram account.
 *
 * Telegram's website only shows some posts ("Please open Telegram to view this post" for big
 * videos, sensitive media, private and protected channels), so yt-dlp can't get those. The
 * same engine as the desktop app (telegram_dl.py + Telethon, packed into assets/telegram.zip)
 * runs with the Python that youtubedl-android bundles; we talk to it in JSON lines.
 */
object Telegram {
    class Error(message: String, val action: String? = null, val cancelled: Boolean = false) : Exception(message)

    data class Status(
        val configured: Boolean = true,
        val signedIn: Boolean = false,
        val name: String = "",
        val step: String? = null,
        val qrUrl: String? = null,
        val hint: String? = null,
        val error: String? = null,
    )

    const val LOGIN_ACTION = "login:telegram"
    const val HIDDEN_MESSAGE = "Telegram only shows this post in the Telegram app (it does this for big videos, " +
        "sensitive media and private or protected channels). Log in to Telegram once in Accounts and try again."
    const val NOT_A_POST = "This Telegram link isn't a post. In Telegram, long-press the video's post, tap Copy Link, " +
        "and paste that."

    val status = MutableStateFlow(Status())

    private val hosts = setOf("t.me", "telegram.me", "telegram.dog")
    private val postPath = Regex("""^/(?:s/)?(?:c/\d+|[A-Za-z]\w{3,})(?:/\d+)?/\d+/?$|^/[A-Za-z]\w{3,}/s/\d+/?$""")

    fun isLink(url: String): Boolean {
        val u = Uri.parse(url)
        return u.scheme == "tg" || u.host.orEmpty().lowercase().removePrefix("www.") in hosts
    }

    fun isPost(url: String): Boolean {
        val u = Uri.parse(url)
        return u.scheme == "tg" || postPath.matches(u.path.orEmpty())
    }

    private fun dataDir(ctx: Context) = File(ctx.filesDir, "telegram").apply { mkdirs() }

    /** Cheap check (no Python): a saved login exists. */
    fun signedIn(ctx: Context): Boolean = runCatching {
        val saved = JSONObject(File(dataDir(ctx), "telegram.json").readText())
        saved.optString("session").isNotEmpty() && saved.optString("name").isNotEmpty()
    }.getOrDefault(false)

    // ---------------------------------------------------------------- engine process

    private var process: Process? = null
    private var input: BufferedWriter? = null
    private val startLock = Mutex()
    private val ids = AtomicInteger(1)
    private val pending = ConcurrentHashMap<Int, CompletableDeferred<JSONObject>>()
    private val progress = ConcurrentHashMap<Int, (Long, Long) -> Unit>()

    private suspend fun ensureStarted(ctx: Context) = startLock.withLock {
        if (process?.let { p -> runCatching { p.exitValue(); false }.getOrDefault(true) } == true) return@withLock // still running
        Engine.ready.first { it } // youtubedl-android has unpacked its Python
        withContext(Dispatchers.IO) {
            val app = ctx.applicationContext
            val zip = File(app.filesDir, "telegram-${BuildConfig.VERSION_CODE}.zip")
            if (!zip.exists()) {
                app.filesDir.listFiles { f -> f.name.startsWith("telegram-") && f.name.endsWith(".zip") }?.forEach { it.delete() }
                val tmp = File(app.filesDir, "telegram.zip.tmp")
                app.assets.open("telegram.zip").use { src -> tmp.outputStream().use { src.copyTo(it) } }
                tmp.renameTo(zip)
            }
            val packages = File(app.noBackupFilesDir, "youtubedl-android/packages")
            val py = File(packages, "python")
            val pb = ProcessBuilder(
                File(app.applicationInfo.nativeLibraryDir, "libpython.so").absolutePath,
                zip.absolutePath, dataDir(app).absolutePath,
            )
            pb.environment().apply {
                put("LD_LIBRARY_PATH", "$py/usr/lib:${File(packages, "ffmpeg")}/usr/lib:${File(packages, "aria2c")}/usr/lib")
                put("SSL_CERT_FILE", "$py/usr/etc/tls/cert.pem")
                put("PYTHONHOME", "$py/usr")
                put("HOME", "$py/usr")
                put("TMPDIR", app.cacheDir.absolutePath)
                put("PYTHONUNBUFFERED", "1")
                if (BuildConfig.TG_API_ID.isNotEmpty()) {
                    put("SAMDL_TG_API_ID", BuildConfig.TG_API_ID)
                    put("SAMDL_TG_API_HASH", BuildConfig.TG_API_HASH)
                }
            }
            val p = pb.start()
            val ready = CompletableDeferred<Unit>()
            thread(name = "telegram-err", isDaemon = true) {
                p.errorStream.bufferedReader().forEachLine { Log.w("Telegram", it) }
            }
            thread(name = "telegram-out", isDaemon = true) {
                try {
                    p.inputStream.bufferedReader().forEachLine { line ->
                        val msg = runCatching { JSONObject(line) }.getOrNull() ?: return@forEachLine
                        val id = msg.optInt("id", -1)
                        when {
                            msg.optBoolean("ready") -> { Log.i("Telegram", "engine ready, AES: ${msg.optString("aes")}"); ready.complete(Unit) }
                            msg.has("progress") -> msg.getJSONArray("progress").let { progress[id]?.invoke(it.getLong(0), it.getLong(1)) }
                            else -> pending.remove(id)?.complete(msg)
                        }
                    }
                } finally {
                    ready.completeExceptionally(Error("The Telegram part of the app didn't start."))
                    val stopped = JSONObject().put("ok", false).put("error", "The Telegram part of the app stopped. Try again.")
                    pending.keys.toList().forEach { pending.remove(it)?.complete(stopped) }
                }
            }
            process = p
            input = p.outputStream.bufferedWriter()
            ready.await()
        }
    }

    private fun send(msg: JSONObject) = synchronized(this) {
        input?.apply { write(msg.toString()); write("\n"); flush() } ?: throw Error("The Telegram part of the app isn't running.")
    }

    /** Runs a command (see telegram_cli.py); returns its result or throws [Error]. */
    private suspend fun call(ctx: Context, cmd: String, args: Map<String, Any?> = emptyMap(), onProgress: ((Long, Long) -> Unit)? = null): JSONObject {
        ensureStarted(ctx)
        val id = ids.getAndIncrement()
        val reply = CompletableDeferred<JSONObject>()
        pending[id] = reply
        onProgress?.let { progress[id] = it }
        try {
            withContext(Dispatchers.IO) { send(JSONObject(args).put("id", id).put("cmd", cmd)) }
            val msg = reply.await()
            if (!msg.optBoolean("ok")) {
                throw Error(msg.optString("error", "Telegram error"), msg.optString("action").ifEmpty { null }, msg.optBoolean("cancelled"))
            }
            return msg.optJSONObject("result") ?: JSONObject()
        } finally {
            pending.remove(id)
            progress.remove(id)
        }
    }

    /** Stops running downloads (Cancel button). */
    fun abortDownloads() {
        progress.keys.forEach { id -> runCatching { send(JSONObject().put("cmd", "abort").put("target", id)) } }
    }

    // ---------------------------------------------------------------- signing in

    private fun JSONObject.toStatus() = Status(
        configured = optBoolean("configured", true),
        signedIn = optBoolean("signed_in"),
        name = optString("name"),
        step = optString("step").takeIf { it.isNotEmpty() && it != "null" },
        qrUrl = optString("qr_url").takeIf { it.isNotEmpty() && it != "null" },
        hint = optString("hint").takeIf { it.isNotEmpty() && it != "null" },
        error = optString("error").takeIf { it.isNotEmpty() && it != "null" },
    )

    /** Sign-in step; errors land in [Status.error] for the dialog. */
    suspend fun login(ctx: Context, cmd: String, args: Map<String, Any?> = emptyMap()): Status {
        val s = try {
            call(ctx, cmd, args).toStatus()
        } catch (e: Error) {
            runCatching { call(ctx, "status").toStatus() }.getOrDefault(status.value).copy(error = e.message)
        }
        status.value = s
        return s
    }

    suspend fun logout(ctx: Context) {
        runCatching { call(ctx, "logout") }
        File(dataDir(ctx), "telegram.json").delete()
        status.value = Status()
    }

    // ---------------------------------------------------------------- posts

    suspend fun details(ctx: Context, url: String): VideoDetails {
        val d = call(ctx, "info", mapOf("url" to url, "thumb_dir" to ctx.cacheDir.absolutePath))
        val kind = d.getString("kind")
        val duration = d.optDouble("duration", 0.0).toInt()
        val opts = d.getJSONArray("options")
        val options = mutableListOf<QualityOption>()
        var top = 0
        for (i in 0 until opts.length()) {
            val o = opts.getJSONObject(i)
            val w = o.optInt("width"); val h = o.optInt("height")
            val res = if (w > 0 && h > 0) minOf(w, h) else h
            if (kind == "video") top = maxOf(top, res)
            val label = when (kind) {
                "video" -> if (res > 0) "${res}p" else "Original"
                "audio" -> "Original audio"
                "photo" -> "Photo"
                else -> o.getString("ext").uppercase() + " file"
            }
            options += QualityOption("tg:" + o.getString("key"), if (kind == "audio") "mp3" else "mp4", label,
                kind == "video" && res >= 720, o.optLong("size"))
        }
        if (kind == "video" && opts.length() > 0) {
            // The smallest copy has the same sound and downloads fastest.
            options += QualityOption("tg-mp3:" + opts.getJSONObject(opts.length() - 1).getString("key"), "mp3", "MP3 Audio",
                false, if (duration > 0) 40_000L * duration else 0)
        }
        return VideoDetails(
            title = d.getString("title"),
            thumbnail = d.optString("thumbnail").takeIf { it.isNotEmpty() && it != "null" },
            duration = duration,
            uploader = d.optString("uploader"),
            site = "Telegram",
            maxResolution = top,
            options = options,
            defaultKey = options.first().key,
            downloadUrl = url,
            note = when (kind) {
                "photo" -> "This Telegram post is a photo."
                "file" -> "This Telegram post is a file: ${d.optString("filename").ifEmpty { options.first().label }}."
                else -> null
            },
        )
    }

    /** Downloads into dir; returns the file. onProgress gets (done, total) bytes. */
    suspend fun download(ctx: Context, url: String, key: String, dir: File, onProgress: (Long, Long) -> Unit): File {
        val r = call(ctx, "download", mapOf("url" to url, "key" to key, "dir" to dir.absolutePath), onProgress)
        return File(r.getString("path"))
    }
}
