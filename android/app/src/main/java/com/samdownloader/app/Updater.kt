package com.samdownloader.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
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

    suspend fun download(ctx: Context, release: Release, onProgress: (Int) -> Unit): File = withContext(Dispatchers.IO) {
        val dir = File(ctx.cacheDir, "updates").apply { deleteRecursively(); mkdirs() }
        val out = File(dir, "SamDownloader-${release.version}.apk")
        val conn = open("https://github.com/$REPO/releases/download/v${release.version}/${apkName()}")
        val total = conn.contentLengthLong
        var done = 0L
        conn.inputStream.use { input ->
            out.outputStream().use { output ->
                val buf = ByteArray(1 shl 16)
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    output.write(buf, 0, n)
                    done += n
                    if (total > 0) onProgress((done * 100 / total).toInt())
                }
            }
        }
        if (total > 0 && done != total) throw IOException("The download was cut off.")
        out
    }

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
