package com.samdownloader.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.util.Log
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * In-app updates. Every release on the public downloads page carries a version.json
 * ({"version": "1.2.2", "notes": "..."}); when it's newer than this app, the app offers to
 * download the APK for this phone's CPU and hands it to Android's installer. The update keeps
 * all settings and logins because it's signed with the same key.
 */
object Updater {
    private const val REPO = "ssalu1515-alt/SamDownloader-downloads"
    private const val FEED = "https://github.com/$REPO/releases/latest/download/version.json"

    data class Release(val version: String, val notes: String)

    private fun parse(v: String) = Regex("""\d+""").findAll(v).take(3).map { it.value.toInt() }.toList()

    private fun newer(a: String, b: String): Boolean {
        val x = parse(a); val y = parse(b)
        for (i in 0 until maxOf(x.size, y.size)) {
            val d = x.getOrElse(i) { 0 } - y.getOrElse(i) { 0 }
            if (d != 0) return d > 0
        }
        return false
    }

    private fun open(url: String): HttpURLConnection =
        (URL(url).openConnection() as HttpURLConnection).apply {
            connectTimeout = 15_000; readTimeout = 30_000
            setRequestProperty("User-Agent", "SamDownloader-Android/${BuildConfig.VERSION_NAME}")
        }

    /** The newer release, or null when up to date / offline. */
    suspend fun check(): Release? = withContext(Dispatchers.IO) {
        runCatching {
            val json = JSONObject(open(FEED).inputStream.bufferedReader().use { it.readText() })
            val v = json.getString("version")
            if (newer(v, BuildConfig.VERSION_NAME)) Release(v, json.optString("notes")) else null
        }.getOrNull()
    }

    /** Same file names as on the download page. */
    private fun apkName(): String = when (Build.SUPPORTED_ABIS.firstOrNull()) {
        "arm64-v8a" -> "SamDownloader-Android.apk"
        "armeabi-v7a" -> "SamDownloader-Android-older-phones.apk"
        else -> "SamDownloader-Android-universal.apk"
    }

    /**
     * Downloads the APK for this phone. A dropped or stalled connection doesn't start over:
     * it carries on from where it stopped (HTTP Range), up to [ATTEMPTS] times in a row
     * without progress.
     */
    suspend fun download(ctx: Context, release: Release, onProgress: (Int) -> Unit): File = withContext(Dispatchers.IO) {
        val dir = File(ctx.cacheDir, "updates").apply { mkdirs() }
        dir.listFiles { f -> !f.name.startsWith("SamDownloader-${release.version}.") }?.forEach { it.delete() }
        // Only the .part file is resumed; the finished name is written last, after the size check,
        // so a leftover file from an interrupted or older download is never handed to the installer.
        val part = File(dir, "SamDownloader-${release.version}.apk.part")
        val out = File(dir, "SamDownloader-${release.version}.apk").apply { delete() }
        val url = "https://github.com/$REPO/releases/download/v${release.version}/${apkName()}"
        var total = -1L
        var failures = 0
        while (true) {
            val have = part.length()
            try {
                val conn = open(url)
                if (have > 0) conn.setRequestProperty("Range", "bytes=$have-")
                if (conn.responseCode == 416) {  // the leftover part doesn't fit this file: start over
                    part.delete()
                    throw IOException("starting the download again")
                }
                val resumed = conn.responseCode == HttpURLConnection.HTTP_PARTIAL
                if (conn.responseCode !in 200..299) throw IOException("HTTP ${conn.responseCode}")
                total = if (resumed) {
                    conn.getHeaderField("Content-Range")?.substringAfter('/')?.toLongOrNull() ?: -1L
                } else {
                    conn.contentLengthLong
                }
                var done = if (resumed) have else 0L
                conn.inputStream.use { input ->
                    java.io.FileOutputStream(part, resumed).use { output ->
                        val buf = ByteArray(1 shl 16)
                        var shown = -1
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            output.write(buf, 0, n)
                            done += n
                            failures = 0  // making progress
                            if (total > 0) {
                                val pct = (done * 100 / total).toInt()
                                if (pct != shown) { shown = pct; onProgress(pct) }
                            }
                        }
                    }
                }
                if (total <= 0) throw IOException("the server didn't say how big the update is")
                if (done != total) throw IOException("cut off at $done of $total bytes")
                break
            } catch (e: IOException) {
                Log.w(TAG, "update download: ${e.message} (attempt ${failures + 1})")
                if (++failures >= ATTEMPTS) throw e
                delay(3_000L * failures)
            }
        }
        if (!part.renameTo(out)) throw IOException("couldn't save the update")
        out
    }

    private const val TAG = "SamDownloaderUpdate"
    private const val ATTEMPTS = 6

    /** Android must allow this app to install updates (asked once). */
    fun canInstall(ctx: Context) = Build.VERSION.SDK_INT < 26 || ctx.packageManager.canRequestPackageInstalls()

    fun askPermission(ctx: Context) {
        ctx.startActivity(
            Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${ctx.packageName}"))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    fun install(ctx: Context, apk: File) {
        val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.updates", apk)
        ctx.startActivity(
            Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }
}
