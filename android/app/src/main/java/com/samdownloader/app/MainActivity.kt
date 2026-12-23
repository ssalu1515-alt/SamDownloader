package com.samdownloader.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.os.Build
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AccountCircle
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Clear
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.foundation.Image
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import kotlinx.coroutines.delay
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import coil.compose.AsyncImage
import kotlinx.coroutines.launch

private val Bg = Color(0xFF0F1020)
private val CardBg = Color(0xFF1A1B33)
private val Line = Color(0xFF2C2E52)
private val Muted = Color(0xFFA0A2C8)
private val Accent = Color(0xFF7C5CFF)
private val Accent2 = Color(0xFFFF4FA3)
private val Ok = Color(0xFF2ECC8F)
private val Err = Color(0xFFFF5C6C)
private val Gradient = Brush.horizontalGradient(listOf(Accent, Accent2))

private val Colors = darkColorScheme(
    primary = Accent, secondary = Accent2, background = Bg, surface = CardBg,
    onPrimary = Color.White, onBackground = Color.White, onSurface = Color.White,
    surfaceVariant = CardBg, outline = Line, error = Err,
)

class MainViewModel : ViewModel() {
    var url by mutableStateOf("")
    var details by mutableStateOf<VideoDetails?>(null)
    var loading by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    var errorAction by mutableStateOf<String?>(null)
    var quality by mutableStateOf("best")
    var tab by mutableIntStateOf(0)
    var telegramLogin by mutableStateOf(false)

    fun fetch(ctx: Context) {
        val link = extractUrl(url) ?: run { error = "Please paste a video link first."; return }
        url = link
        details = null
        error = null
        errorAction = null
        loading = true
        Engine.clearResult()
        viewModelScope.launch {
            try {
                details = Engine.details(ctx, link).also { quality = it.defaultKey }
            } catch (e: Exception) {
                error = Engine.friendlyError(e)
                errorAction = (e as? UserFacingException)?.action
            } finally {
                loading = false
            }
        }
    }

    companion object {
        private val urlRegex = Regex("""https?://\S+""")
        fun extractUrl(text: String?) = text?.let { urlRegex.find(it)?.value?.trimEnd('.', ',', ')') }
    }
}

class MainActivity : ComponentActivity() {
    private val vm: MainViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleShare(intent)
        setContent { MaterialTheme(colorScheme = Colors) { AppRoot(vm) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleShare(intent)
    }

    /** Links shared from Instagram, TikTok, YouTube... land here. */
    private fun handleShare(intent: Intent?) {
        if (intent?.action != Intent.ACTION_SEND) return
        val link = MainViewModel.extractUrl(intent.getStringExtra(Intent.EXTRA_TEXT)) ?: return
        vm.url = link
        vm.tab = 0
        vm.fetch(this)
    }
}

@Composable
private fun AppRoot(vm: MainViewModel) {
    val ctx = LocalContext.current
    var loginSite by remember { mutableStateOf<Cookies.Site?>(null) }

    val permissions = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {}
    LaunchedEffect(Unit) {
        val wanted = buildList {
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
            if (Build.VERSION.SDK_INT < 29) add(Manifest.permission.WRITE_EXTERNAL_STORAGE)
        }
        if (wanted.isNotEmpty()) permissions.launch(wanted.toTypedArray())
    }

    loginSite?.let { site ->
        LoginScreen(site) { loginSite = null }
        return
    }
    if (vm.telegramLogin) {
        TelegramLoginDialog(onClose = { vm.telegramLogin = false }) {
            // Logged in: retry the link that needed it.
            vm.telegramLogin = false
            if (vm.errorAction == Telegram.LOGIN_ACTION) { vm.tab = 0; vm.fetch(ctx) }
        }
    }

    UpdateDialog()

    Scaffold(
        containerColor = Bg,
        bottomBar = {
            NavigationBar(containerColor = CardBg) {
                val items = listOf(
                    Triple("Download", painterResource(R.drawable.ic_download), 0),
                    Triple("Status", painterResource(R.drawable.ic_status), 1),
                )
                items.forEach { (label, icon, i) ->
                    NavigationBarItem(
                        selected = vm.tab == i, onClick = { vm.tab = i },
                        icon = { Icon(icon, label) }, label = { Text(label) },
                    )
                }
                NavigationBarItem(
                    selected = vm.tab == 3, onClick = { vm.tab = 3 },
                    icon = { Icon(Icons.Default.DateRange, "History") }, label = { Text("History") },
                )
                NavigationBarItem(
                    selected = vm.tab == 2, onClick = { vm.tab = 2 },
                    icon = { Icon(Icons.Default.AccountCircle, "Accounts") }, label = { Text("Accounts") },
                )
            }
        },
    ) { pad ->
        Box(Modifier.padding(pad).fillMaxSize()) {
            when (vm.tab) {
                0 -> DownloadScreen(vm)
                1 -> StatusScreen()
                3 -> HistoryScreen(vm)
                else -> AccountsScreen(onLogin = { loginSite = it }, onTelegram = { vm.telegramLogin = true })
            }
        }
    }
}

// ---------------------------------------------------------------- History tab

/** Every download, newest first, grouped by day; deleted files can be downloaded again. */
@Composable
private fun HistoryScreen(vm: MainViewModel) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val items by History.items.collectAsStateWithLifecycle()
    var query by remember { mutableStateOf("") }
    var confirmClear by remember { mutableStateOf(false) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { scope.launch { History.refresh(ctx) } }  // files deleted meanwhile

    val shown = items.filter { e ->
        query.isBlank() || listOf(e.title, e.site, e.link).any { it.contains(query.trim(), ignoreCase = true) }
    }
    val dayFormat = remember { java.text.SimpleDateFormat("EEEE, d MMMM yyyy", java.util.Locale.getDefault()) }
    val timeFormat = remember { android.text.format.DateFormat.getTimeFormat(ctx) }
    fun dayOf(ms: Long): String {
        val day = java.util.Calendar.getInstance().apply { timeInMillis = ms }
        val today = java.util.Calendar.getInstance()
        fun same(a: java.util.Calendar, b: java.util.Calendar) =
            a.get(java.util.Calendar.YEAR) == b.get(java.util.Calendar.YEAR) && a.get(java.util.Calendar.DAY_OF_YEAR) == b.get(java.util.Calendar.DAY_OF_YEAR)
        val yesterday = java.util.Calendar.getInstance().apply { add(java.util.Calendar.DAY_OF_YEAR, -1) }
        return when { same(day, today) -> "Today"; same(day, yesterday) -> "Yesterday"; else -> dayFormat.format(java.util.Date(ms)) }
    }

    if (confirmClear) {
        AlertDialog(
            onDismissRequest = { confirmClear = false }, containerColor = CardBg,
            title = { Text("Clear history?") },
            text = { Text("The list of downloads is cleared. Your downloaded videos stay in the Gallery.") },
            confirmButton = { TextButton(onClick = { confirmClear = false; scope.launch { History.clear(ctx) } }) { Text("Clear") } },
            dismissButton = { TextButton(onClick = { confirmClear = false }) { Text("Cancel") } },
        )
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("History", fontSize = 26.sp, fontWeight = FontWeight.Bold)
        Text("Everything you download, newest first. Deleted a video? Tap Download again.", color = Muted, fontSize = 13.sp)
        if (items.isNotEmpty()) {
            OutlinedTextField(
                value = query, onValueChange = { query = it }, modifier = Modifier.fillMaxWidth(),
                placeholder = { Text("Search history...") }, singleLine = true,
                trailingIcon = { if (query.isNotEmpty()) IconButton(onClick = { query = "" }) { Icon(Icons.Default.Clear, "Clear") } },
            )
        }
        if (shown.isEmpty()) {
            Text(if (items.isEmpty()) "Nothing downloaded yet." else "Nothing in your history matches that.", color = Muted)
        }
        var lastDay: String? = null
        shown.forEach { e ->
            val day = dayOf(e.time)
            if (day != lastDay) {
                lastDay = day
                Text(day.uppercase(), color = Muted, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(top = 6.dp))
            }
            HistoryRow(
                e, timeFormat.format(java.util.Date(e.time)),
                onAgain = { vm.url = e.link; vm.tab = 0; vm.fetch(ctx) },
                onRemove = { scope.launch { History.remove(ctx, e.id) } },
            )
        }
        if (items.isNotEmpty()) {
            OutlinedButton(onClick = { confirmClear = true }, modifier = Modifier.fillMaxWidth()) { Text("Clear history") }
        }
        Credit()
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun HistoryRow(e: History.Entry, time: String, onAgain: () -> Unit, onRemove: () -> Unit) {
    val ctx = LocalContext.current
    val saved = e.uri?.let { MediaSaver.Saved(android.net.Uri.parse(it), e.mime ?: "video/*", e.location ?: "") }
    Card(colors = CardDefaults.cardColors(containerColor = CardBg), shape = RoundedCornerShape(14.dp)) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (e.thumbnail != null) {
                    AsyncImage(
                        model = e.thumbnail, contentDescription = null, contentScale = ContentScale.Crop,
                        modifier = Modifier.width(96.dp).aspectRatio(16f / 9f).clip(RoundedCornerShape(8.dp)).background(Color.Black),
                    )
                    Spacer(Modifier.width(12.dp))
                }
                Column(Modifier.weight(1f)) {
                    Text(e.title, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Row {
                        Text(listOf(time, e.site, e.qualityLabel, if (e.size > 0) formatSize(e.size) else "")
                            .filter { it.isNotBlank() }.joinToString(" • ") + " • ", color = Muted, fontSize = 12.sp)
                        Text(if (e.exists) "saved" else "file deleted", color = if (e.exists) Muted else Err, fontSize = 12.sp)
                    }
                }
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = onAgain, colors = ButtonDefaults.buttonColors(containerColor = Accent)) { Text("Download again") }
                if (e.exists && saved != null) {
                    OutlinedButton(onClick = { openFile(ctx, saved) }) { Text("Open") }
                    OutlinedButton(onClick = { shareFile(ctx, saved) }) { Text("Share") }
                }
                OutlinedButton(onClick = onRemove) { Text("Remove") }
            }
        }
    }
}

/** Offers a newer version from the download page when one is out (see Updater.kt). */
@Composable
private fun UpdateDialog() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var release by remember { mutableStateOf<Updater.Release?>(null) }
    var progress by remember { mutableStateOf<Int?>(null) }
    var apk by remember { mutableStateOf<java.io.File?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var laterUntil by remember { mutableLongStateOf(0L) }
    // Every time the app comes to the front (not only at first start, since Android often keeps
    // it in memory); after "Later" it stays quiet for an hour.
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        if (release == null && progress == null && System.currentTimeMillis() > laterUntil) {
            scope.launch { Updater.check()?.let { release = it } }
        }
    }
    val later = { release = null; laterUntil = System.currentTimeMillis() + 60 * 60 * 1000L }
    val r = release ?: return

    fun install(file: java.io.File) {
        if (Updater.canInstall(ctx)) {
            error = null
            Updater.install(ctx, file)
        } else {
            error = "Turn on \"Allow from this source\" for SamDownloader on the next screen, then come back and tap Install."
            Updater.askPermission(ctx)
        }
    }

    val downloading = progress != null && apk == null
    AlertDialog(
        onDismissRequest = { if (!downloading) later() },
        containerColor = CardBg,
        title = { Text("Update available") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("SamDownloader ${r.version} is ready (you have ${BuildConfig.VERSION_NAME}). Your downloads, settings and logins stay.")
                if (r.notes.isNotBlank()) Text(r.notes, color = Muted, fontSize = 13.sp)
                if (downloading) {
                    LinearProgressIndicator(progress = { (progress ?: 0) / 100f }, Modifier.fillMaxWidth(), color = Accent, trackColor = Line)
                }
                error?.let { Text(it, color = Err, fontSize = 13.sp) }
            }
        },
        confirmButton = {
            TextButton(enabled = !downloading, onClick = {
                apk?.let { install(it); return@TextButton }
                error = null
                progress = 0
                scope.launch {
                    try {
                        val file = Updater.download(ctx, r) { progress = it }
                        apk = file
                        install(file)
                    } catch (e: Exception) {
                        android.util.Log.w("SamDownloaderUpdate", "update failed", e)
                        progress = null
                        error = "Couldn't download the update. Check your internet and tap Update now to carry on where it stopped."
                    }
                }
            }) { Text(if (apk != null) "Install" else if (downloading) "Downloading ${progress}%" else "Update now") }
        },
        dismissButton = { if (!downloading) TextButton(onClick = { later() }) { Text("Later") } },
    )
}

// ---------------------------------------------------------------- Download tab

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DownloadScreen(vm: MainViewModel) {
    val ctx = LocalContext.current
    val dl by Engine.download.collectAsStateWithLifecycle()
    val engineReady by Engine.ready.collectAsStateWithLifecycle()
    val initError by Engine.initError.collectAsStateWithLifecycle()

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Header()

        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("YouTube", "Instagram", "Facebook", "TikTok", "Snapchat", "LinkedIn", "X", "Pinterest", "Reddit", "Vimeo", "Telegram", "+1800 more")
                .forEach { Chip(it) }
        }

        Card(colors = CardDefaults.cardColors(containerColor = CardBg), shape = RoundedCornerShape(16.dp)) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedTextField(
                    value = vm.url, onValueChange = { vm.url = it },
                    modifier = Modifier.fillMaxWidth(),
                    placeholder = { Text("Paste video link here...") },
                    singleLine = true,
                    trailingIcon = {
                        if (vm.url.isNotEmpty()) IconButton(onClick = { vm.url = ""; vm.details = null; vm.error = null }) {
                            Icon(Icons.Default.Clear, "Clear")
                        }
                    },
                )
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedButton(onClick = {
                        val cm = ctx.getSystemService(ClipboardManager::class.java)
                        val text = cm.primaryClip?.getItemAt(0)?.coerceToText(ctx)?.toString()
                        if (text.isNullOrBlank()) vm.error = "Clipboard is empty - copy a video link first."
                        else { vm.url = text; vm.fetch(ctx) }
                    }, modifier = Modifier.weight(1f)) { Text("Paste") }
                    GradientButton("Get Video", Modifier.weight(1f), enabled = !vm.loading) { vm.fetch(ctx) }
                }

                if (vm.loading) {
                    LinearProgressIndicator(Modifier.fillMaxWidth(), color = Accent, trackColor = Line)
                    Text(if (engineReady) "Looking up video..." else "Preparing download engine (first launch takes a moment)...", color = Muted, fontSize = 13.sp)
                }
                initError?.let { Text(it, color = Err) }
                vm.error?.let { Text(it, color = Err) }
                if (vm.errorAction == Telegram.LOGIN_ACTION) {
                    GradientButton("Log in to Telegram", Modifier.fillMaxWidth()) { vm.telegramLogin = true }
                }

                vm.details?.let { d -> VideoCard(vm, d, dl) }
            }
        }

        Text(
            "Tip: in Instagram, TikTok, YouTube or Facebook tap Share → SamDownloader to download straight away.\n\n" +
                "Private or login-only videos? Log in once in the Accounts tab.\n\n" +
                "Videos are saved to Movies/SamDownloader, audio to Music/SamDownloader, photos to Pictures/SamDownloader - they appear in your Gallery.",
            color = Muted, fontSize = 13.sp,
        )
        Credit()
    }
}

@Composable
private fun Credit() {
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), horizontalArrangement = Arrangement.Center) {
        Text("Developed by ", color = Muted, fontSize = 13.sp)
        Text(
            "SA Brothers", fontSize = 13.sp, fontWeight = FontWeight.Bold,
            style = LocalTextStyle.current.copy(brush = Gradient),
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun VideoCard(vm: MainViewModel, d: VideoDetails, dl: DownloadState) {
    val ctx = LocalContext.current
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (d.thumbnail != null) {
            AsyncImage(
                model = d.thumbnail, contentDescription = null, contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(RoundedCornerShape(12.dp)).background(Color.Black),
            )
        }
        Text(d.title, fontWeight = FontWeight.SemiBold, fontSize = 16.sp, maxLines = 3, overflow = TextOverflow.Ellipsis)
        val meta = listOf(d.site, d.uploader, formatDuration(d.duration), d.maxResolution.takeIf { it > 0 }?.let { "up to ${it}p" })
            .filter { !it.isNullOrBlank() }.joinToString(" • ")
        if (meta.isNotEmpty()) Text(meta, color = Muted, fontSize = 13.sp)
        d.note?.let {
            Text(
                it, fontSize = 13.sp, lineHeight = 18.sp,
                modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(Color(0xFF2A2160)).padding(10.dp),
            )
        }

        // MP4 Video / MP3 Audio switch, then the qualities for that type.
        val kind = d.options.firstOrNull { it.key == vm.quality }?.kind ?: "mp4"
        Row(
            Modifier.clip(RoundedCornerShape(10.dp)).background(Bg).padding(3.dp),
            horizontalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            // Photo posts (Instagram) only have the Photos choice; videos have MP4 and MP3.
            val kinds = if (d.options.any { it.kind == "photo" }) listOf("photo" to "Photos")
            else listOf("mp4" to "MP4 Video", "mp3" to "MP3 Audio")
            kinds.forEach { (k, label) ->
                val selected = kind == k
                Box(
                    Modifier.clip(RoundedCornerShape(8.dp))
                        .background(if (selected) Gradient else Brush.linearGradient(listOf(Color.Transparent, Color.Transparent)))
                        .clickable(enabled = !dl.running && d.options.any { it.kind == k }) {
                            if (k != kind) {
                                vm.quality = d.options.firstOrNull { it.kind == k && it.key == d.defaultKey }?.key
                                    ?: d.options.first { it.kind == k }.key
                                Engine.clearResult()
                            }
                        }
                        .padding(horizontal = 16.dp, vertical = 9.dp),
                ) { Text(label, color = if (selected) Color.White else Muted, fontWeight = FontWeight.SemiBold, fontSize = 14.sp) }
            }
        }
        Text(if (kind == "mp3") "Audio (320 kbps)" else if (kind == "photo") "Original quality" else "Quality", color = Muted, fontSize = 12.sp)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            d.options.filter { it.kind == kind }.forEach { o ->
                FilterChip(
                    selected = vm.quality == o.key,
                    onClick = { vm.quality = o.key; Engine.clearResult() },
                    enabled = !dl.running,
                    label = {
                        Column(Modifier.padding(vertical = 4.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(o.label, fontWeight = FontWeight.Medium)
                                if (o.hd) Text(
                                    "HD", fontSize = 9.sp, fontWeight = FontWeight.Bold, color = Color.White,
                                    modifier = Modifier.padding(start = 5.dp).clip(RoundedCornerShape(3.dp))
                                        .background(Gradient).padding(horizontal = 4.dp, vertical = 1.dp),
                                )
                            }
                            if (o.sizeBytes > 0) Text("~" + formatSize(o.sizeBytes), fontSize = 11.sp, color = Muted)
                        }
                    },
                    colors = FilterChipDefaults.filterChipColors(selectedContainerColor = Color(0xFF2A2160), selectedLabelColor = Color.White),
                )
            }
        }

        when (dl.phase) {
            Phase.DOWNLOADING, Phase.PROCESSING -> {
                LinearProgressIndicator(
                    progress = { dl.percent / 100f }, modifier = Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(4.dp)),
                    color = Accent2, trackColor = Line,
                )
                Text(
                    if (dl.phase == Phase.PROCESSING) (if (kind == "mp3") "Converting to MP3..." else "Finishing file...")
                    else "Downloading ${dl.percent.toInt()}%" + if (dl.etaSeconds > 0) " • ${formatDuration(dl.etaSeconds.toInt())} left" else "",
                    color = Muted, fontSize = 13.sp,
                )
                OutlinedButton(onClick = { Engine.cancel() }, modifier = Modifier.fillMaxWidth()) { Text("Cancel") }
            }
            Phase.DONE -> {
                Text(if (dl.count > 1) "Done! Saved ${dl.count} files to ${dl.saved?.location}" else "Done! Saved to ${dl.saved?.location}", color = Ok)
                dl.saved?.let { saved ->
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        GradientButton("Open", Modifier.weight(1f)) { openFile(ctx, saved) }
                        OutlinedButton(onClick = { shareFile(ctx, saved) }, modifier = Modifier.weight(1f)) { Text("Share") }
                    }
                }
            }
            else -> {
                dl.error?.let { Text(it, color = Err) }
                GradientButton("Download", Modifier.fillMaxWidth()) {
                    val label = d.options.firstOrNull { it.key == vm.quality }?.label ?: vm.quality
                    Engine.start(ctx, d.downloadUrl, d.title, vm.quality, d.saveName,
                        History.Meta(link = vm.url, title = d.title, thumbnail = d.thumbnail, site = d.site, qualityLabel = label),
                        media = d.media)
                }
            }
        }
    }
}

// ---------------------------------------------------------------- Status tab

@Composable
private fun StatusScreen() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var source by remember { mutableStateOf(Statuses.Source.WHATSAPP) }
    var tree by remember(source) { mutableStateOf(Statuses.grantedTree(ctx, source)) }
    var items by remember(source) { mutableStateOf<List<Statuses.Item>?>(null) }
    val savedNames = remember { mutableStateListOf<String>() }

    suspend fun reload() {
        items = tree?.let { runCatching { Statuses.list(ctx, it) }.getOrDefault(emptyList()) }
    }
    LaunchedEffect(tree) { reload() }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) {
            Statuses.saveGrant(ctx, source, uri)
            tree = uri
        }
    }

    Column(Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Status Saver", fontSize = 24.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
            if (tree != null) IconButton(onClick = { scope.launch { reload() } }) { Icon(Icons.Default.Refresh, "Refresh") }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Statuses.Source.entries.forEach { s ->
                FilterChip(
                    selected = source == s, onClick = { source = s }, label = { Text(s.label) },
                    colors = FilterChipDefaults.filterChipColors(selectedContainerColor = Color(0xFF2A2160), selectedLabelColor = Color.White),
                )
            }
        }

        if (tree == null) {
            Card(colors = CardDefaults.cardColors(containerColor = CardBg)) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("How it works", fontWeight = FontWeight.SemiBold)
                    Text(
                        "1. Open ${source.label} and view the statuses you want.\n" +
                            "2. Come back and tap Allow access.\n" +
                            "3. The \".Statuses\" folder opens - tap \"Use this folder\" then \"Allow\".\n\n" +
                            "You only need to do this once.",
                        color = Muted, fontSize = 14.sp,
                    )
                    GradientButton("Allow access", Modifier.fillMaxWidth()) {
                        try {
                            picker.launch(Statuses.initialUri(source))
                        } catch (e: ActivityNotFoundException) {
                            Toast.makeText(ctx, "No folder picker available on this phone", Toast.LENGTH_LONG).show()
                        }
                    }
                }
            }
            return@Column
        }

        val list = items
        when {
            list == null -> LinearProgressIndicator(Modifier.fillMaxWidth(), color = Accent, trackColor = Line)
            list.isEmpty() -> Text("No statuses found. View some statuses in ${source.label} first, then tap refresh.", color = Muted)
            else -> LazyVerticalGrid(
                columns = GridCells.Adaptive(110.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(list, key = { it.uri.toString() }) { item ->
                    StatusTile(item, saved = item.name in savedNames) {
                        scope.launch {
                            runCatching { Statuses.save(ctx, item) }
                                .onSuccess {
                                    savedNames += item.name
                                    Toast.makeText(ctx, "Saved to ${it.location}", Toast.LENGTH_SHORT).show()
                                }
                                .onFailure { Toast.makeText(ctx, "Could not save: ${it.message}", Toast.LENGTH_LONG).show() }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun StatusTile(item: Statuses.Item, saved: Boolean, onSave: () -> Unit) {
    val ctx = LocalContext.current
    Column(Modifier.clip(RoundedCornerShape(10.dp)).background(CardBg)) {
        Box(
            Modifier.fillMaxWidth().aspectRatio(0.75f).clickable {
                openFile(ctx, MediaSaver.Saved(item.uri, if (item.isVideo) "video/*" else "image/*", ""))
            },
        ) {
            AsyncImage(model = item.uri, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
            if (item.isVideo) Icon(
                Icons.Default.PlayArrow, "Video", tint = Color.White,
                modifier = Modifier.align(Alignment.Center).size(40.dp).background(Color(0x88000000), RoundedCornerShape(20.dp)),
            )
        }
        TextButton(onClick = onSave, enabled = !saved, modifier = Modifier.fillMaxWidth()) {
            if (saved) Icon(Icons.Default.Check, null, tint = Ok, modifier = Modifier.size(16.dp))
            Text(if (saved) " Saved" else "Save", color = if (saved) Ok else Color.White)
        }
    }
}

// ---------------------------------------------------------------- Accounts tab

@Composable
private fun AccountsScreen(onLogin: (Cookies.Site) -> Unit, onTelegram: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var refresh by remember { mutableIntStateOf(0) }
    val tg by Telegram.status.collectAsStateWithLifecycle()
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Accounts", fontSize = 24.sp, fontWeight = FontWeight.Bold)
        Text(
            "Public videos download without logging in. Log in only if a video is private, a story, or the site asks for login. " +
                "Your login stays on this phone and is only used to download.",
            color = Muted, fontSize = 13.sp,
        )
        key(refresh, tg) {
            val tgIn = Telegram.signedIn(ctx)
            Card(colors = CardDefaults.cardColors(containerColor = CardBg)) {
                Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("Telegram", fontWeight = FontWeight.SemiBold)
                        Text(
                            if (tgIn) "Logged in" + (tg.name.takeIf { it.isNotEmpty() }?.let { " as $it" } ?: "")
                            else "For posts that only open in the Telegram app, and private channels",
                            color = if (tgIn) Ok else Muted, fontSize = 13.sp,
                        )
                    }
                    if (tgIn) OutlinedButton(onClick = { scope.launch { Telegram.logout(ctx); refresh++ } }) { Text("Log out") }
                    else GradientButton("Log in", onClick = onTelegram)
                }
            }
            Cookies.sites.forEach { site ->
                val loggedIn = Cookies.isLoggedIn(site)
                Card(colors = CardDefaults.cardColors(containerColor = CardBg)) {
                    Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(site.name, fontWeight = FontWeight.SemiBold)
                            Text(if (loggedIn) "Logged in" else "Not logged in", color = if (loggedIn) Ok else Muted, fontSize = 13.sp)
                        }
                        if (loggedIn) OutlinedButton(onClick = { Cookies.logout(site); refresh++ }) { Text("Log out") }
                        else GradientButton("Log in") { onLogin(site) }
                    }
                }
            }
        }
    }
}

/** Telegram sign-in: phone number, the code Telegram sends, then the two-step password if set.
 *  A QR code is offered for people with Telegram on another device. */
@Composable
private fun TelegramLoginDialog(onClose: () -> Unit, onSignedIn: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val s by Telegram.status.collectAsStateWithLifecycle()
    var mode by remember { mutableStateOf("phone") }
    var busy by remember { mutableStateOf(false) }
    var phone by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var apiId by remember { mutableStateOf("") }
    var apiHash by remember { mutableStateOf("") }

    fun run(cmd: String, args: Map<String, Any?> = emptyMap()) = scope.launch {
        busy = true
        val r = Telegram.login(ctx, cmd, args)
        busy = false
        if (r.signedIn) onSignedIn()
    }
    LaunchedEffect(Unit) { busy = true; Telegram.login(ctx, "status"); busy = false }
    val step = when {
        !s.configured -> "config"
        s.step != null && s.step != "qr" -> s.step!!
        else -> s.step ?: mode
    }
    // The QR code changes every 30 seconds, and signs in by itself once scanned.
    LaunchedEffect(step) {
        while (step == "qr") {
            delay(2000)
            if (Telegram.login(ctx, "status").signedIn) onSignedIn()
        }
    }
    val close = { scope.launch { Telegram.login(ctx, "cancel") }; onClose() }

    Dialog(onDismissRequest = { close() }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Card(
            colors = CardDefaults.cardColors(containerColor = CardBg), shape = RoundedCornerShape(16.dp),
            modifier = Modifier.fillMaxWidth().padding(16.dp),
        ) {
            Column(
                Modifier.verticalScroll(rememberScrollState()).padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Log in to Telegram", fontSize = 20.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                    IconButton(onClick = { close() }) { Icon(Icons.Default.Clear, "Close") }
                }
                when (step) {
                    "config" -> {
                        Text("One-time setup: open my.telegram.org, log in, choose API development tools, create an app " +
                            "(any name), then paste its api_id and api_hash here.", color = Muted, fontSize = 13.sp)
                        OutlinedTextField(apiId, { apiId = it }, Modifier.fillMaxWidth(), label = { Text("api_id") }, singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                        OutlinedTextField(apiHash, { apiHash = it }, Modifier.fillMaxWidth(), label = { Text("api_hash") }, singleLine = true)
                        GradientButton("Continue", Modifier.fillMaxWidth(), enabled = !busy) {
                            run("config", mapOf("api_id" to apiId, "api_hash" to apiHash))
                        }
                    }
                    "qr" -> {
                        s.qrUrl?.let { url ->
                            val bmp = remember(url) { qrBitmap(url) }
                            Image(bmp.asImageBitmap(), "QR code", Modifier.size(220.dp).align(Alignment.CenterHorizontally)
                                .clip(RoundedCornerShape(12.dp)).background(Color.White).padding(8.dp))
                        } ?: LinearProgressIndicator(Modifier.fillMaxWidth(), color = Accent, trackColor = Line)
                        Text("1. Open Telegram on your other phone or computer.\n2. Go to Settings → Devices → Link Desktop Device.\n" +
                            "3. Point it at this code.", color = Muted, fontSize = 14.sp)
                        TextButton(onClick = { scope.launch { Telegram.login(ctx, "cancel") }; mode = "phone" }) {
                            Text("Use phone number instead", color = Accent)
                        }
                    }
                    "code" -> {
                        Text((s.hint ?: "Telegram sent you a login code.") + " Enter it here:", color = Muted, fontSize = 13.sp)
                        OutlinedTextField(code, { code = it }, Modifier.fillMaxWidth(), label = { Text("Login code") }, singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                        GradientButton("Log in", Modifier.fillMaxWidth(), enabled = !busy) { run("code", mapOf("code" to code)) }
                    }
                    "password" -> {
                        Text("This account has two-step verification. Enter your Telegram password. ${s.hint.orEmpty()}",
                            color = Muted, fontSize = 13.sp)
                        OutlinedTextField(password, { password = it }, Modifier.fillMaxWidth(), label = { Text("Telegram password") },
                            singleLine = true, visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
                        GradientButton("Log in", Modifier.fillMaxWidth(), enabled = !busy) { run("password", mapOf("password" to password)) }
                    }
                    else -> {
                        Text("Your phone number with the country code:", color = Muted, fontSize = 13.sp)
                        OutlinedTextField(phone, { phone = it }, Modifier.fillMaxWidth(), placeholder = { Text("+92 300 1234567") },
                            singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone))
                        GradientButton("Send code", Modifier.fillMaxWidth(), enabled = !busy) { run("phone", mapOf("phone" to phone)) }
                        TextButton(onClick = { mode = "qr"; run("qr") }) { Text("Telegram on another device? Use a QR code", color = Accent) }
                    }
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth(), color = Accent, trackColor = Line)
                s.error?.let { Text(it, color = Err, fontSize = 14.sp) }
                Text("Needed for Telegram posts that only open in the Telegram app, and for private channels you've joined. " +
                    "Your login stays on this phone and is only used to download.", color = Muted, fontSize = 12.sp)
            }
        }
    }
}

private fun qrBitmap(text: String, size: Int = 480): Bitmap {
    val m = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, size, size, mapOf(EncodeHintType.MARGIN to 1))
    val px = IntArray(size * size) { if (m[it % size, it / size]) 0xFF000000.toInt() else 0xFFFFFFFF.toInt() }
    return Bitmap.createBitmap(px, size, size, Bitmap.Config.ARGB_8888)
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun LoginScreen(site: Cookies.Site, onDone: () -> Unit) {
    BackHandler { CookieManager.getInstance().flush(); onDone() }
    Column(Modifier.fillMaxSize().background(Bg).systemBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("Log in to ${site.name}", fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f).padding(start = 8.dp))
            GradientButton("Done") { CookieManager.getInstance().flush(); onDone() }
        }
        AndroidView(
            modifier = Modifier.fillMaxSize(),
            factory = { c ->
                WebView(c).apply {
                    settings.javaScriptEnabled = true
                    settings.domStorageEnabled = true
                    CookieManager.getInstance().setAcceptCookie(true)
                    CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
                    webViewClient = WebViewClient()
                    loadUrl(site.loginUrl)
                }
            },
        )
    }
}

// ---------------------------------------------------------------- shared bits

@Composable
private fun Header() {
    Column {
        Text(
            "SamDownloader", fontSize = 30.sp, fontWeight = FontWeight.Bold,
            style = LocalTextStyle.current.copy(brush = Gradient),
        )
        Text("Paste a video or status link and download in HD.", color = Muted)
    }
}

@Composable
private fun Chip(text: String) {
    Text(
        text, fontSize = 12.sp, color = Muted,
        modifier = Modifier.clip(RoundedCornerShape(50)).background(CardBg).padding(horizontal = 12.dp, vertical = 5.dp),
    )
}

@Composable
private fun GradientButton(text: String, modifier: Modifier = Modifier, enabled: Boolean = true, onClick: () -> Unit) {
    val shape = RoundedCornerShape(10.dp)
    Button(
        onClick = onClick, enabled = enabled, shape = shape,
        modifier = modifier
            .heightIn(min = 44.dp)
            .background(if (enabled) Gradient else Brush.linearGradient(listOf(Line, Line)), shape),
        colors = ButtonDefaults.buttonColors(containerColor = Color.Transparent, disabledContainerColor = Color.Transparent),
    ) { Text(text, color = Color.White, fontWeight = FontWeight.SemiBold) }
}

private fun formatDuration(seconds: Int): String? {
    if (seconds <= 0) return null
    val h = seconds / 3600
    val m = seconds % 3600 / 60
    val s = seconds % 60
    return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%d:%02d".format(m, s)
}

private fun formatSize(bytes: Long): String =
    if (bytes >= 1_000_000_000) "%.1f GB".format(bytes / 1e9) else "${maxOf(1, bytes / 1_000_000)} MB"

private fun openFile(ctx: Context, saved: MediaSaver.Saved) {
    val intent = Intent(Intent.ACTION_VIEW).setDataAndType(saved.uri, saved.mime)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    try {
        ctx.startActivity(intent)
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(ctx, "No app found to open this file", Toast.LENGTH_SHORT).show()
    }
}

private fun shareFile(ctx: Context, saved: MediaSaver.Saved) {
    val send = Intent(Intent.ACTION_SEND).setType(saved.mime)
        .putExtra(Intent.EXTRA_STREAM, saved.uri)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    ctx.startActivity(Intent.createChooser(send, "Share via"))
}
