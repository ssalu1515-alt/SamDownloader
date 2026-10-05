package com.samdownloader.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import androidx.documentfile.provider.DocumentFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * WhatsApp keeps statuses you've viewed in a hidden ".Statuses" folder.
 * The user grants access to it once through the system folder picker.
 */
object Statuses {
    enum class Source(val label: String, val folder: String) {
        WHATSAPP("WhatsApp", "Android/media/com.whatsapp/WhatsApp/Media/.Statuses"),
        BUSINESS("WA Business", "Android/media/com.whatsapp.w4b/WhatsApp Business/Media/.Statuses"),
    }

    data class Item(val uri: Uri, val name: String, val isVideo: Boolean, val modified: Long)

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("statuses", Context.MODE_PRIVATE)

    fun initialUri(source: Source): Uri = DocumentsContract.buildDocumentUri(
        "com.android.externalstorage.documents", "primary:${source.folder}",
    )

    fun grantedTree(ctx: Context, source: Source): Uri? {
        val saved = prefs(ctx).getString(source.name, null)?.let(Uri::parse) ?: return null
        val stillGranted = ctx.contentResolver.persistedUriPermissions.any { it.uri == saved && it.isReadPermission }
        return saved.takeIf { stillGranted }
    }

    fun saveGrant(ctx: Context, source: Source, tree: Uri) {
        ctx.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION)
        prefs(ctx).edit().putString(source.name, tree.toString()).apply()
    }

    suspend fun list(ctx: Context, tree: Uri): List<Item> = withContext(Dispatchers.IO) {
        val root = DocumentFile.fromTreeUri(ctx, tree) ?: return@withContext emptyList()
        root.listFiles()
            .filter { it.isFile && it.name?.startsWith(".") == false }
            .mapNotNull { f ->
                val type = f.type ?: MediaSaver.mimeOf(f.name.orEmpty())
                when {
                    type.startsWith("video/") -> Item(f.uri, f.name!!, true, f.lastModified())
                    type.startsWith("image/") -> Item(f.uri, f.name!!, false, f.lastModified())
                    else -> null
                }
            }
            .sortedByDescending { it.modified }
    }

    suspend fun save(ctx: Context, item: Item): MediaSaver.Saved = withContext(Dispatchers.IO) {
        MediaSaver.save(ctx, "Status_${item.name}") {
            ctx.contentResolver.openInputStream(item.uri) ?: error("Status file is no longer available")
        }
    }
}
