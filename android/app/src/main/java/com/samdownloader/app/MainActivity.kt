package com.samdownloader.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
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
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.ViewModel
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
    var quality by mutableStateOf("best")
    var tab by mutableIntStateOf(0)

    fun fetch(ctx: Context) {
        val link = extractUrl(url) ?: run { error = "Please paste a video link first."; return }
        url = link
        details = null
        error = null
        loading = true
        Engine.clearResult()
        viewModelScope.launch {
            try {
                details = Engine.details(ctx, link).also { quality = it.defaultKey }
            } catch (e: Exception) {
                error = Engine.friendlyError(e)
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
                else -> AccountsScreen(onLogin = { loginSite = it })
            }
        }
    }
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
            listOf("YouTube", "Instagram", "Facebook", "TikTok", "Snapchat", "LinkedIn", "X", "Pinterest", "Reddit", "Vimeo", "+1800 more")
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

                vm.details?.let { d -> VideoCard(vm, d, dl) }
            }
        }

        Text(
            "Tip: in Instagram, TikTok, YouTube or Facebook tap Share → SamDownloader to download straight away.\n\n" +
                "Private or login-only videos? Log in once in the Accounts tab.\n\n" +
                "Videos are saved to Movies/SamDownloader, audio to Music/SamDownloader - they appear in your Gallery.",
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
            "MR SALLU", fontSize = 13.sp, fontWeight = FontWeight.Bold,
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
        val kind = if (vm.quality == "mp3") "mp3" else "mp4"
        Row(
            Modifier.clip(RoundedCornerShape(10.dp)).background(Bg).padding(3.dp),
            horizontalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            listOf("mp4" to "MP4 Video", "mp3" to "MP3 Audio").forEach { (k, label) ->
                val selected = kind == k
                Box(
                    Modifier.clip(RoundedCornerShape(8.dp))
                        .background(if (selected) Gradient else Brush.linearGradient(listOf(Color.Transparent, Color.Transparent)))
                        .clickable(enabled = !dl.running) {
                            if (k != kind) {
                                vm.quality = if (k == "mp3") "mp3" else d.defaultKey
                                Engine.clearResult()
                            }
                        }
                        .padding(horizontal = 16.dp, vertical = 9.dp),
                ) { Text(label, color = if (selected) Color.White else Muted, fontWeight = FontWeight.SemiBold, fontSize = 14.sp) }
            }
        }
        Text(if (kind == "mp3") "Audio (320 kbps)" else "Quality", color = Muted, fontSize = 12.sp)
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
                    if (dl.phase == Phase.PROCESSING) (if (vm.quality == "mp3") "Converting to MP3..." else "Finishing MP4 file...")
                    else "Downloading ${dl.percent.toInt()}%" + if (dl.etaSeconds > 0) " • ${formatDuration(dl.etaSeconds.toInt())} left" else "",
                    color = Muted, fontSize = 13.sp,
                )
                OutlinedButton(onClick = { Engine.cancel() }, modifier = Modifier.fillMaxWidth()) { Text("Cancel") }
            }
            Phase.DONE -> {
                Text("Done! Saved to ${dl.saved?.location}", color = Ok)
                dl.saved?.let { saved ->
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        GradientButton("Open", Modifier.weight(1f)) { openFile(ctx, saved) }
                        OutlinedButton(onClick = { shareFile(ctx, saved) }, modifier = Modifier.weight(1f)) { Text("Share") }
                    }
                }
            }
            else -> {
                dl.error?.let { Text(it, color = Err) }
                GradientButton("Download", Modifier.fillMaxWidth()) { Engine.start(ctx, d.downloadUrl, d.title, vm.quality, d.saveName) }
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
private fun AccountsScreen(onLogin: (Cookies.Site) -> Unit) {
    var refresh by remember { mutableIntStateOf(0) }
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
        key(refresh) {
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
