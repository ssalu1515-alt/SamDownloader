"""SamDownloader - paste a link, get the video in HD.

Powered by yt-dlp (supports YouTube, Instagram, Facebook, TikTok, Snapchat,
LinkedIn, X/Twitter, Pinterest, Reddit, Vimeo, Dailymotion and 1800+ more).
"""
import atexit
import base64
import io
import os
import shutil
import subprocess
import sys
import threading
import time
import json
import re
import secrets
import socket
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.serving import make_server
import qrcode
import qrcode.image.svg
import yt_dlp

import secure_store
import telegram_dl
import updater

FROZEN = getattr(sys, "frozen", False)
IS_WINDOWS = sys.platform == "win32"
# iOS app: no ffmpeg or subprocesses. Video and audio are downloaded separately and
# joined by AVFoundation in the Swift host (see ios/); audio is saved as M4A.
IS_IOS = sys.platform == "ios"
EXE = ".exe" if IS_WINDOWS else ""
# Bundled resources (templates, ffmpeg) live in _MEIPASS when packaged (.exe / .app);
# user files (cookies.txt) live next to the executable / script.
RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
BASE_DIR = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
BIN_DIR = os.path.join(RES_DIR, "bin")  # ffmpeg + qjs (bundled into the app)
DOWNLOAD_DIR = os.environ.get("SAMDL_DOWNLOAD_DIR") or os.path.join(os.path.expanduser("~"), "Downloads", "SamDownloader")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
if os.environ.get("SAMDL_DATA_DIR"):
    DATA_DIR = os.environ["SAMDL_DATA_DIR"]
elif IS_WINDOWS:
    DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SamDownloader")
elif sys.platform == "darwin":
    DATA_DIR = os.path.expanduser("~/Library/Application Support/SamDownloader")
else:
    DATA_DIR = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "SamDownloader")
COOKIE_FILE = os.path.join(DATA_DIR, "cookies.txt")  # encrypted on Windows/Mac (secure_store)
secure_store.migrate(COOKIE_FILE)  # plain-text logins saved by versions before 1.2.3

app = Flask(__name__, template_folder=os.path.join(RES_DIR, "templates"))
jobs = {}  # job_id -> dict(status, percent, speed, eta, filename, error)
TG = telegram_dl.Telegram(DATA_DIR, RES_DIR)  # downloads through the user's Telegram account

VIDEO_QUALITIES = (2160, 1440, 1080, 720, 480, 360)
DEFAULT_QUALITY = 1080


def quality_opts(quality):
    """yt-dlp options for 'mp3', 'best' or a resolution like '1080'.

    Resolution is the video's smaller side (so a vertical 1080x1920 TikTok is 1080p).
    At equal resolution H.264/AAC is preferred: the MP4 plays everywhere (phones,
    WhatsApp, TVs) and merging is a quick copy instead of a re-encode.
    """
    if quality == "mp3":
        if IS_IOS:  # no ffmpeg to convert; M4A (AAC) plays everywhere
            return {"format": "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best"}
        return {
            "format": "bestaudio/best",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"}],
        }
    res = f"res:{int(quality)}" if quality.isdigit() else "res"
    if IS_IOS:
        # AVFoundation can only join H.264/HEVC video with AAC audio into an MP4.
        return {
            "format": ("bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[vcodec^=avc1]+bestaudio[acodec^=mp4a]"
                       "/best[ext=mp4][vcodec^=avc1]/best[ext=mp4]/best"),
            "format_sort": [res, "vcodec:h264", "acodec:m4a"],
        }
    return {
        "format": "bestvideo*+bestaudio/best",
        "format_sort": [res, "vcodec:h264", "acodec:m4a"],
        "merge_output_format": "mp4",
    }


def resolution(f):
    w, h = f.get("width"), f.get("height")
    return min(w, h) if w and h else h


def base_opts():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "restrictfilenames": False,
        "windowsfilenames": True,
        # Speed: YouTube sometimes throttles a download session to ~25 KB/s.
        # If speed drops below 300 KB/s yt-dlp fetches fresh links; smaller range
        # requests also dodge the throttle. Fragmented streams (Facebook, X,
        # Instagram, TikTok live...) download 4 pieces at a time.
        "throttledratelimit": 300_000,
        "http_chunk_size": 5_242_880,
        "concurrent_fragment_downloads": 4,
        "retries": 10,
        "fragment_retries": 10,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
            )
        },
    }
    # YouTube needs a JavaScript runtime to unlock full-quality formats.
    # The bundled QuickJS works everywhere; deno/node are used if installed.
    runtimes = {}
    for name in ("deno", "node"):
        if shutil.which(name):
            runtimes[name] = {}
    qjs = os.path.join(BIN_DIR, "qjs" + EXE)
    if os.path.isfile(qjs):
        runtimes["quickjs"] = {"path": qjs}
    if runtimes and not IS_IOS:  # iOS uses the in-process JavaScriptCore solver (ios/app/samdl_jsc.py)
        opts["js_runtimes"] = runtimes
    if os.path.isfile(os.path.join(BIN_DIR, "ffmpeg" + EXE)):
        opts["ffmpeg_location"] = BIN_DIR
    # Logins made in the app (or a cookies.txt placed next to the app) let yt-dlp get
    # past YouTube's bot check and download private/login-only posts.
    # The app's own logins are stored encrypted (secure_store), so yt-dlp gets them as an
    # in-memory stream and never as a plain file on disk.
    text = _cookie_text()
    if text:
        opts["cookiefile"] = _CookieStream(text)
    elif os.path.isfile(os.path.join(BASE_DIR, "cookies.txt")):
        opts["cookiefile"] = os.path.join(BASE_DIR, "cookies.txt")
    return opts


def site_for_url(url):
    host = urlparse(url).netloc.lower()
    if "youtu" in host:
        return "youtube"
    for key, site in SITES.items():
        if host == site["domain"] or host.endswith("." + site["domain"]):
            return key
    return None


# ------------------------------------------------------------------ instagram
# Instagram's Share button gives links yt-dlp doesn't know (instagram.com/share/..., and
# instagram.com/s/... for story highlights), and photo posts make yt-dlp stop with
# "There is no video in this post": the photos are downloaded straight from Instagram instead.

_IG_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_NO_SCHEME_RE = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?/", re.I)  # www.instagram.com/p/...
_IG_ITEM_RE = re.compile(r"instagram\.com/(?:[^/?#]+/)?(?:p|reels?|tv|stories)/", re.I)
_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _is_instagram(url):
    host = urlparse(url).netloc.lower().split(":")[0]
    return host == "instagram.com" or host.endswith(".instagram.com")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def resolve_link(url):
    """The link yt-dlp understands for an Instagram share link; other links unchanged, except that
    an address pasted without https:// gets it (the site couldn't be recognised otherwise)."""
    if _NO_SCHEME_RE.match(url):
        url = "https://" + url
    if not _is_instagram(url):
        return url
    parts = [p for p in urlparse(url).path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "s":  # /s/<base64 of "highlight:<id>">?story_media_id=...
        code = parts[1]
        try:
            decoded = base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)).decode()
        except Exception:  # noqa: BLE001
            return url
        kind, _, ident = decoded.partition(":")
        if kind == "highlight" and ident.isdigit():
            media = re.search(r"story_media_id=(\d+)", url)
            return (f"https://www.instagram.com/stories/highlights/{ident}/"
                    + (f"?story_media_id={media.group(1)}" if media else ""))
        return url
    if parts and parts[0] == "share":  # redirects to the post / reel
        opener = urllib.request.build_opener(_NoRedirect)
        current = url
        for _ in range(6):
            try:
                with opener.open(urllib.request.Request(current, headers={"User-Agent": _BROWSER_UA}), timeout=15) as r:
                    page = r.read(400_000).decode("utf-8", "replace")
                m = re.search(r'<link rel="canonical" href="([^"]+)"', page) or \
                    re.search(r'property="og:url" content="([^"]+)"', page)
                return m.group(1) if m and _IG_ITEM_RE.search(m.group(1)) else current
            except urllib.error.HTTPError as e:
                loc = e.headers.get("Location")
                if e.code not in (301, 302, 303, 307, 308) or not loc:
                    return current
                current = urllib.parse.urljoin(current, loc)
                nxt = re.search(r"[?&]next=([^&]+)", current)
                if "/accounts/login" in current and nxt:  # login wall: the post is in ?next=
                    return urllib.parse.urljoin("https://www.instagram.com", urllib.parse.unquote(nxt.group(1)))
                if _IG_ITEM_RE.search(current):
                    return current
            except Exception:  # noqa: BLE001 - offline etc.: let yt-dlp report it
                return url
    return url


def story_shortcode(url):
    """For a highlight link that points at one story: that story's id as yt-dlp names it."""
    m = re.search(r"instagram\.com/stories/highlights/\d+/?\?story_media_id=(\d+)", url)
    if not m:
        return None
    n, out = int(m.group(1)), ""
    while n:
        n, r = divmod(n, 64)
        out = _IG_ALPHABET[r] + out
    return out or None


def link_opts(url, opts):
    """Adds what a particular link needs to yt-dlp's options."""
    code = story_shortcode(url)
    if code:
        opts["match_filter"] = yt_dlp.utils.match_filter_func(f"id={code}")
    return opts


def is_photo_post_error(err, url):
    low = str(err).lower()
    return _is_instagram(url) and ("there is no video in this post" in low or "no video formats found" in low)


def _image_score(t):
    if t.get("width"):
        return t["width"] * (t.get("height") or t["width"])
    m = re.search(r"stp=[^&]*?_[ps](\d+)x(\d+)", t.get("url", ""))
    return int(m.group(1)) * int(m.group(2)) if m else 10 ** 8  # no size in the link: the original


def instagram_media(url):
    """(info, [{"url", "ext", "kind"}]) for an Instagram post whose items are (some of them) photos."""
    opts = link_opts(url, base_opts())
    opts["ignore_no_formats_error"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        data = ydl.extract_info(url, download=False, process=False)
    items = list(data.get("entries") or []) if data.get("_type") == "playlist" else [data]
    media = []
    for item in items:
        if not item:
            continue
        videos = [f for f in item.get("formats") or []
                  if f.get("url") and not f.get("manifest_url") and not str(f.get("format_id", "")).startswith("dash")]
        if videos:
            best = max(videos, key=lambda f: (f.get("width") or 0) * (f.get("height") or 0))
            media.append({"url": best["url"], "ext": "mp4", "kind": "video"})
            continue
        thumbs = [t for t in item.get("thumbnails") or [] if t.get("url")]
        if thumbs:
            best = max(thumbs, key=_image_score)["url"]
            ext = os.path.splitext(urlparse(best).path)[1].lstrip(".").lower() or "jpg"
            media.append({"url": best, "ext": ext if ext in ("jpg", "jpeg", "png", "webp", "heic") else "jpg",
                          "kind": "photo"})
    return data, media


def media_label(media):
    photos = sum(1 for m in media if m["kind"] == "photo")
    if photos == len(media):
        return "Photo" if photos == 1 else f"{photos} photos"
    return f"{len(media)} items ({photos} photo{'s' if photos != 1 else ''})"


def _download_media(job, url, save_name):
    """Saves an Instagram photo post's photos (and the videos among them) to DOWNLOAD_DIR."""
    data, media = instagram_media(url)
    if not media:
        raise RuntimeError("No photo or video was found in this post.")
    channel = data.get("channel") or ""
    title = f"Post by {channel}" if channel else (data.get("title") or "Instagram post")
    base = save_name or f"{title} [{data.get('id') or uuid.uuid4().hex[:8]}]"
    base = re.sub(r'[\\/:*?"<>|]+', " ", base).strip()[:150]
    headers = {"User-Agent": _BROWSER_UA, "Referer": "https://www.instagram.com/"}
    paths = []
    for i, m in enumerate(media):
        if job.get("cancel"):
            raise yt_dlp.utils.DownloadCancelled("Cancelled")
        name = base + (f" {i + 1}" if len(media) > 1 else "") + "." + m["ext"]
        path = os.path.join(DOWNLOAD_DIR, name)
        with urllib.request.urlopen(urllib.request.Request(m["url"], headers=headers), timeout=60) as r, \
                open(path + ".part", "wb") as out:
            shutil.copyfileobj(r, out)
        os.replace(path + ".part", path)
        paths.append(path)
        job.update(status="downloading", percent=round((i + 1) * 100 / len(media), 1), speed="", eta="")
    return paths


def friendly_error(err, url=""):
    """Returns (message, action). action is e.g. 'login:youtube' when signing in would fix it."""
    if isinstance(err, telegram_dl.TelegramError):
        return str(err), err.action
    msg = str(err).replace("ERROR: ", "")
    low = msg.lower()
    site = site_for_url(url)
    login = f"login:{site}" if site else None
    bot_check = "not a bot" in low or "confirm you" in low or "confirm that you" in low
    if bot_check and (site == "youtube" or "[youtube" in low):
        return ("YouTube is asking to confirm you're not a bot. This happens when an internet "
                "connection has downloaded a lot. Sign in to YouTube once and try again, "
                "or wait a few hours.", "login:youtube")
    if bot_check:
        name = SITES[site]["name"] if site else "This site"
        return (f"{name} wants to check that you're not a robot. Sign in to {name} once and try again, "
                "or wait a while."), login
    if is_photo_post_error(err, url):
        return "This post has no video. Look it up again to download its photos.", None
    if "empty media response" in low:
        return "Instagram didn't show this post. If it's private, sign in to Instagram and try again.", login
    if "[drm]" in low or "drm protection" in low or "drm protected" in low:
        return ("This site protects its videos with DRM (copy protection), so they can't be downloaded. "
                "Netflix, Disney+, Prime Video and Apple Music work this way too."), None
    if telegram_dl.is_telegram(url) and not TG.signed_in():
        return TELEGRAM_HIDDEN, "login:telegram"
    if "unsupported url" in low:
        return "This link isn't supported. Make sure you copied the full post/video link.", None
    if any(w in low for w in ("login", "log in", "sign in", "cookies", "private", "rate-limit")):
        name = SITES[site]["name"] if site else "the site"
        return f"This video is private or needs you to be signed in. Sign in to {name} and try again.", login
    if "404" in low or "not found" in low:
        return "Video not found. The link may be wrong, deleted, or expired.", None
    if "unable to download webpage" in low or "getaddrinfo" in low:
        return "Network error - check your internet connection.", None
    return msg[:300], None


# ------------------------------------------------------------------ spotify
# Spotify audio is DRM-protected and can't be downloaded. Instead the song's name and
# artist are read from Spotify and the same song is found on YouTube.

# Streaming services whose catalogue is DRM-protected. Without this check yt-dlp's
# generic extractor may grab an unrelated trailer from the page.
DRM_MESSAGE = ("This site protects its videos with DRM (copy protection), so they can't be downloaded. "
               "Netflix, Disney+, Prime Video and Apple Music work this way.")
# DRM sites whose title pages also carry the official trailer as a plain MP4 (og:video).
TRAILER_SITES = ("netflix.com",)
DRM_SITES = ("netflix.com", "disneyplus.com", "primevideo.com", "hulu.com", "max.com", "hbomax.com",
             "music.apple.com", "tv.apple.com", "hotstar.com", "jiocinema.com", "zee5.com", "sonyliv.com",
             "peacocktv.com", "paramountplus.com", "crunchyroll.com", "deezer.com", "tidal.com")

SPOTIFY_RE = re.compile(r"open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist|episode|show|artist)/([A-Za-z0-9]+)")


class SpotifyError(Exception):
    pass


def spotify_track(url):
    """Returns dict(name, artists, duration, cover) for a Spotify song link."""
    m = SPOTIFY_RE.search(url)
    if not m:
        return None
    kind, track_id = m.groups()
    if kind != "track":
        raise SpotifyError("Only single Spotify songs are supported. Open the song in Spotify, "
                           "tap Share → Copy Song Link, and paste that.")
    req = urllib.request.Request(f"https://open.spotify.com/embed/track/{track_id}",
                                 headers={"User-Agent": base_opts()["http_headers"]["User-Agent"]})
    try:
        html = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "replace")
        data = json.loads(re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S).group(1))
        entity = data["props"]["pageProps"]["state"]["data"]["entity"]
    except Exception as e:  # noqa: BLE001
        raise SpotifyError("Couldn't read this Spotify song. Check the link and your internet connection.") from e
    images = (entity.get("visualIdentity") or {}).get("image") or entity.get("coverArt", {}).get("sources") or []
    return {
        "name": entity["name"],
        "artists": [a["name"] for a in entity.get("artists") or []],
        "duration": (entity.get("duration") or 0) / 1000,
        "cover": max(images, key=lambda i: i.get("maxWidth") or i.get("width") or 0).get("url") if images else None,
    }


def find_on_youtube(track):
    """Best YouTube match: official 'Topic' uploads and matching length win."""
    query = f"{', '.join(track['artists'])} - {track['name']}"
    with yt_dlp.YoutubeDL(dict(base_opts(), extract_flat="in_playlist")) as ydl:
        results = [e for e in (ydl.extract_info(f"ytsearch5:{query}", download=False).get("entries") or []) if e]
    if not results:
        raise SpotifyError(f"Couldn't find \"{query}\" on YouTube.")

    def score(rank_entry):
        rank, e = rank_entry
        s = -rank  # YouTube's own ranking
        if track["duration"] and e.get("duration"):
            diff = abs(e["duration"] - track["duration"])
            s += 5 if diff <= 3 else 2 if diff <= 10 else -5
        if (e.get("channel") or "").endswith("- Topic"):
            s += 3  # auto-generated official audio
        return s

    best = max(enumerate(results), key=score)[1]
    return best.get("url") or f"https://www.youtube.com/watch?v={best['id']}"


# ------------------------------------------------------------------ accounts
# Sign-in happens in a window of the Windows app (desktop.py sets LOGIN_HANDLER);
# cookies are stored in COOKIE_FILE in the user's AppData and only sent to yt-dlp.

SITES = {
    "youtube": {"name": "YouTube", "domain": "youtube.com", "session": "LOGIN_INFO",
                "login": "https://accounts.google.com/ServiceLogin?service=youtube"
                         "&continue=https%3A%2F%2Fwww.youtube.com%2F"},
    "instagram": {"name": "Instagram", "domain": "instagram.com", "session": "sessionid",
                  "login": "https://www.instagram.com/accounts/login/"},
    "facebook": {"name": "Facebook", "domain": "facebook.com", "session": "c_user",
                 "login": "https://www.facebook.com/login/"},
    "tiktok": {"name": "TikTok", "domain": "tiktok.com", "session": "sessionid",
               "login": "https://www.tiktok.com/login"},
    "x": {"name": "X / Twitter", "domain": "x.com", "session": "auth_token",
          "login": "https://x.com/i/flow/login"},
}
LOGIN_HANDLER = None  # callable(site_key) provided by the desktop app
_cookie_lock = threading.Lock()


def _cookie_text():
    return secure_store.read_text(COOKIE_FILE)


def _keep(ln):
    return ln.strip() and (not ln.startswith("#") or ln.startswith("#HttpOnly_"))


def _cookie_lines():
    return [ln for ln in (_cookie_text() or "").splitlines() if _keep(ln)]


def _write_cookie_lines(lines):
    secure_store.write_text(COOKIE_FILE, "# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n")


def _cookie_key(line):
    f = line.split("\t")
    return (_line_domain(line), f[2], f[5]) if len(f) >= 7 else None


class _CookieStream(io.StringIO):
    """The logins handed to yt-dlp in memory. yt-dlp writes the cookies it refreshed back into
    it when it finishes (truncate + write); those new values are then saved for the logins that
    are still there. Cookies aren't added or brought back, so a sign-out made meanwhile sticks."""

    def truncate(self, size=None):
        self.seek(0)
        result = super().truncate(0)
        timer = threading.Timer(1.0, self._store)  # after yt-dlp has written them all
        timer.daemon = True
        timer.start()
        return result

    def _store(self):
        fresh = {_cookie_key(ln): ln for ln in self.getvalue().splitlines() if _keep(ln) and _cookie_key(ln)}
        with _cookie_lock:
            lines = _cookie_lines()
            updated = [fresh.get(_cookie_key(ln), ln) for ln in lines]
            if updated != lines:
                _write_cookie_lines(updated)


def _line_domain(line):
    return line.split("\t", 1)[0].removeprefix("#HttpOnly_").lstrip(".").lower()


def _belongs(line, domain):
    d = _line_domain(line)
    return d == domain or d.endswith("." + domain)


def save_site_cookies(site_key, cookies):
    """cookies: list of dicts with name, value, domain, path, expires (unix), secure, httponly."""
    domain = SITES[site_key]["domain"]
    new = []
    for c in cookies:
        host = c["domain"] or domain
        prefix = "#HttpOnly_" if c.get("httponly") else ""
        sub = "TRUE" if host.startswith(".") else "FALSE"
        secure = "TRUE" if c.get("secure") else "FALSE"
        new.append(f"{prefix}{host}\t{sub}\t{c.get('path') or '/'}\t{secure}\t{int(c['expires'])}\t{c['name']}\t{c['value']}")
    with _cookie_lock:
        _write_cookie_lines([ln for ln in _cookie_lines() if not _belongs(ln, domain)] + new)


def signed_in(site_key):
    site = SITES[site_key]
    return any(_belongs(ln, site["domain"]) and ln.split("\t")[5:6] == [site["session"]] for ln in _cookie_lines())


def sign_out(site_key):
    with _cookie_lock:
        _write_cookie_lines([ln for ln in _cookie_lines() if not _belongs(ln, SITES[site_key]["domain"])])


# ------------------------------------------------------------------ phone mode
# "Use on iPhone": serves this same page on the local Wi-Fi so a phone can use it in
# Safari (iOS doesn't allow a downloader app like this). Off until the user turns it
# on; other devices must present the secret key from the QR code, and can't use the
# computer-only endpoints below.

PHONE_PORT = 8765
LOCAL_ONLY_ENDPOINTS = {"login", "logout", "open_folder", "phone_start", "online_start", "online_stop",
                        "save_cookies", "storage_clear", "telegram_status", "telegram_config", "telegram_qr",
                        "telegram_phone", "telegram_code", "telegram_password", "telegram_cancel", "telegram_logout",
                        "update_install", "update_page", "phone_reset", "link_status", "desktop_settings",
                        "desktop_settings_save", "desktop_show", "history_open"}
_phone_server = None


PHONE_KEY_FILE = os.path.join(DATA_DIR, "phone_key")  # encrypted like the logins


def _phone_key(new=False):
    """Kept across restarts so a phone's Home Screen shortcut keeps working, until the user
    makes a new link (then every old link and saved phone stops working)."""
    secure_store.migrate(PHONE_KEY_FILE)
    key = None if new else (secure_store.read_text(PHONE_KEY_FILE) or "").strip()
    if not key:
        key = secrets.token_urlsafe(16)
        secure_store.write_text(PHONE_KEY_FILE, key)
    return key


PHONE_KEY = _phone_key()

# ------------------------------------------------------------------ this computer's own page
# The app's window talks to this server on 127.0.0.1. Any website open in the user's browser
# can send requests there too, so: every request must name this computer as its address (stops
# "DNS rebinding" sites from reading replies), and every command (POST) must carry LOCAL_TOKEN,
# a secret only the app's own page gets (stops other sites from triggering actions).
LOCAL_TOKEN = os.environ.get("SAMDL_LOCAL_TOKEN") or secrets.token_urlsafe(24)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
TOKEN_HEADER = "X-SamDL-Token"


def _host_is_local():
    host = request.host.lower()
    name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    return name in LOCAL_HOSTS


def is_local():
    # The online link's connector (cloudflared) runs on this computer, so its visitors
    # also come from 127.0.0.1: anything reaching the phone server counts as remote.
    return (request.remote_addr in ("127.0.0.1", "::1")
            and request.environ.get("SERVER_PORT") != str(PHONE_PORT)
            and "Cf-Connecting-Ip" not in request.headers)


@app.before_request
def guard_remote():
    if is_local():
        if not _host_is_local():
            return "SamDownloader: wrong address.", 403
        if request.method not in ("GET", "HEAD", "OPTIONS") and not secrets.compare_digest(
                request.headers.get(TOKEN_HEADER, ""), LOCAL_TOKEN):
            return jsonify(error="This request didn't come from SamDownloader's own window."), 403
        return None
    if PHONE_KEY not in (request.args.get("t"), request.cookies.get("sdt")):
        return "SamDownloader: scan the QR code shown in the app on your computer.", 403
    if request.endpoint in LOCAL_ONLY_ENDPOINTS:
        return jsonify(error="This only works on the computer running SamDownloader."), 403
    return None


@app.after_request
def remember_phone(resp):
    resp.headers["X-SamDownloader"] = "1"  # the relay tells this apart from "computer offline" errors
    if not is_local() and request.args.get("t") == PHONE_KEY:
        # httponly: page scripts can't read it; secure on the https online link.
        online = "Cf-Connecting-Ip" in request.headers
        resp.set_cookie("sdt", PHONE_KEY, max_age=365 * 24 * 3600, samesite="Lax", httponly=True, secure=online)
    return resp


def lan_ip():
    """This computer's address on the local network (no traffic is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return None


def _start_phone_server():
    """Returns an error message, or None once the phone server is listening."""
    global _phone_server
    if _phone_server is None:
        try:
            _phone_server = make_server("0.0.0.0", PHONE_PORT, app, threaded=True)
        except OSError:
            return f"Port {PHONE_PORT} is in use by another program."
        threading.Thread(target=_phone_server.serve_forever, daemon=True).start()
    return None


def _link_response(url, **extra):
    qr = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2)
    return jsonify(url=url, qr=qr.to_string(encoding="unicode"), **extra)


@app.post("/api/phone/start")
def phone_start():
    ip = lan_ip()
    if not ip or ip.startswith("127."):
        return jsonify(error="This computer isn't connected to Wi-Fi or a network."), 400
    error = _start_phone_server()
    if error:
        return jsonify(error=error), 400
    if load_settings()["link"] != "online":
        save_settings(link="wifi")
    return _link_response(f"http://{ip}:{PHONE_PORT}/?t={PHONE_KEY}")


@app.post("/api/phone/reset")
def phone_reset():
    """New secret key: every link shared before, and every phone that used one, stops working."""
    global PHONE_KEY
    PHONE_KEY = _phone_key(new=True)
    return jsonify(ok=True)


# ------------------------------------------------------------------ online link
# Same phone page, reachable from anywhere (mobile data too) through a free Cloudflare
# quick tunnel: cloudflared (bundled in bin/) connects out to Cloudflare, which gives a
# random https://….trycloudflare.com address. Nothing is opened on the router. The
# address changes each time it starts; visitors still need the secret key in the link.

_tunnel = {"proc": None, "url": None}
_tunnel_lock = threading.Lock()
TUNNEL_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _cloudflared():
    path = os.path.join(BIN_DIR, "cloudflared" + EXE)
    return path if os.path.isfile(path) else shutil.which("cloudflared")


def _stop_tunnel():
    proc, _tunnel["proc"], _tunnel["url"] = _tunnel["proc"], None, None
    if proc and proc.poll() is None:
        proc.terminate()


def _start_tunnel(timeout=45):
    """Returns (url, error)."""
    if _tunnel["proc"] and _tunnel["proc"].poll() is None and _tunnel["url"]:
        return _tunnel["url"], None
    _stop_tunnel()
    exe = _cloudflared()
    if not exe:
        return None, "The online link part (cloudflared) is missing. Reinstall SamDownloader."
    proc = subprocess.Popen(
        [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{PHONE_PORT}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0)
    _close_with_app(proc)
    found, log = threading.Event(), []

    def read():  # cloudflared logs to stderr; keep draining it so it never blocks
        for line in proc.stderr:
            log.append(line)
            m = TUNNEL_URL.search(line)
            if m and not found.is_set():
                _tunnel["url"] = m.group(0)
                found.set()
        found.set()  # exited

    _tunnel["proc"] = proc
    threading.Thread(target=read, daemon=True).start()
    if not found.wait(timeout) or not _tunnel["url"]:
        tail = " ".join(log[-3:]).strip()
        _stop_tunnel()
        return None, ("Couldn't create the online link. Check the internet connection and try again."
                      + (f" ({tail[:200]})" if tail else ""))
    _relay_register(_tunnel["url"])
    return _tunnel["url"], None


# ------------------------------------------------------------------ permanent link
# The quick tunnel's address changes on every start/reconnect, which would break a link saved
# on an iPhone. The relay (relay/worker.js, a Cloudflare Worker) gives this computer a fixed
# address, https://<relay>/p/<id>, and forwards to whatever the tunnel's address is now.
# This computer registers each new tunnel address with its own secret.

# The deployed Worker (relay/, on the SamDownloader Cloudflare account); SAMDL_RELAY overrides it for tests.
RELAY_URL = (os.environ.get("SAMDL_RELAY") or "https://samdownloader-link.samdownloader-link.workers.dev").rstrip("/")
RELAY_FILE = os.path.join(DATA_DIR, "relay")  # this computer's link id + secret (encrypted)
_relay = {"ok": False, "at": 0.0}


def _relay_identity():
    try:
        saved = json.loads(secure_store.read_text(RELAY_FILE) or "{}")
    except ValueError:
        saved = {}
    if not (saved.get("id") and saved.get("secret")):
        saved = {"id": secrets.token_urlsafe(12), "secret": secrets.token_urlsafe(32)}
        secure_store.write_text(RELAY_FILE, json.dumps(saved))
    return saved


def _tunnel_answers(tunnel_url, wait=90):
    """A new quick-tunnel address takes a little while to work from the internet; switching the
    permanent link to it before then would show phones the "computer is off" page."""
    deadline = time.time() + wait
    while time.time() < deadline:
        try:
            req = urllib.request.Request(f"{tunnel_url}/manifest.webmanifest", headers={"User-Agent": "SamDownloader"})
            with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 - our own tunnel
                if r.headers.get("X-SamDownloader"):
                    return True
        except urllib.error.HTTPError as e:
            if e.headers.get("X-SamDownloader"):  # e.g. 403 "scan the QR code": it's us, so it works
                return True
        except Exception:  # noqa: BLE001 - not reachable yet
            pass
        time.sleep(3)
    return False


def _relay_register(tunnel_url):
    if not RELAY_URL:
        return False
    _tunnel_answers(tunnel_url)
    me = _relay_identity()
    body = json.dumps({"id": me["id"], "secret": me["secret"], "url": tunnel_url}).encode()
    for attempt in range(3):
        try:
            req = urllib.request.Request(f"{RELAY_URL}/register", data=body, method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "User-Agent": f"SamDownloader/{telegram_dl.APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 - our relay
                ok = r.status == 200
            if ok and not _relay["ok"]:
                _relay_reaches_us(me["id"])  # a brand-new link takes a moment to spread
            _relay.update(ok=ok, at=time.time())
            return ok
        except Exception as e:  # noqa: BLE001 - retried; the link still works by its tunnel address
            print(f"relay register failed ({attempt + 1}/3): {e}", flush=True)
            time.sleep(3)
    _relay["ok"] = False
    return False


def _relay_reaches_us(link_id, wait=75):
    """Cloudflare spreads a newly registered link around the world within about a minute; the
    QR code is only shown once the permanent address really reaches this computer."""
    deadline = time.time() + wait
    while time.time() < deadline:
        try:
            req = urllib.request.Request(f"{RELAY_URL}/p/{link_id}/manifest.webmanifest",
                                         headers={"User-Agent": "SamDownloader"})
            with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 - our relay
                if r.headers.get("X-SamDownloader"):
                    return True
        except urllib.error.HTTPError as e:
            if e.headers.get("X-SamDownloader"):  # this computer answered (403 without the key)
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(4)
    return False


def permanent_link():
    return f"{RELAY_URL}/p/{_relay_identity()['id']}?t={PHONE_KEY}" if RELAY_URL and _relay["ok"] else None


atexit.register(_stop_tunnel)

_job = None  # Windows job object that takes cloudflared down with the app


def _close_with_app(proc):
    """Windows: put the child in a job that ends when SamDownloader ends, even if it's killed
    or crashes, so no internet link is ever left running on its own."""
    global _job
    if not IS_WINDOWS:
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if _job is None:
            class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD), ("IoCounters", ctypes.c_uint64 * 6),
                            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
            job = k32.CreateJobObjectW(None, None)
            limits = Limits(LimitFlags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            _job = job
        k32.AssignProcessToJobObject(_job, int(proc._handle))
    except Exception as e:  # noqa: BLE001 - the link still works; it just isn't tied to the app
        print("couldn't tie cloudflared to the app:", e, flush=True)


@app.post("/api/online/start")
def online_start():
    error = _start_phone_server()
    if error:
        return jsonify(error=error), 400
    with _tunnel_lock:
        url, error = _start_tunnel()
    if error:
        return jsonify(error=error), 502
    save_settings(link="online")
    fixed = permanent_link()
    return _link_response(fixed or f"{url}/?t={PHONE_KEY}", permanent=bool(fixed))


@app.post("/api/online/stop")
def online_stop():
    with _tunnel_lock:
        _stop_tunnel()
    save_settings(link="wifi" if _phone_server else "off")
    return jsonify(ok=True)


# ------------------------------------------------------------------ running in the background
# The desktop app (desktop.py) can keep running in the tray / menu bar after its window is
# closed, and start with the computer, so the iPhone link keeps working. The link that was on
# comes back by itself at start, and a dropped online link reconnects (watchdog below).

SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
_DEFAULTS = {"background": True, "autostart": False, "link": "off"}
_settings_lock = threading.Lock()
DESKTOP = None  # set by desktop.py: object with show() and set_autostart(on) -> error or None


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    return {k: saved.get(k, v) for k, v in _DEFAULTS.items()}


def save_settings(**changes):
    with _settings_lock:
        s = dict(load_settings(), **changes)
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f)
        os.replace(tmp, SETTINGS_FILE)
        return s


def current_link():
    """(url, online) of the iPhone link that's on now, or (None, False)."""
    if _tunnel["url"] and _tunnel["proc"] and _tunnel["proc"].poll() is None:
        return permanent_link() or f"{_tunnel['url']}/?t={PHONE_KEY}", True
    ip = lan_ip()
    if _phone_server and ip and not ip.startswith("127."):
        return f"http://{ip}:{PHONE_PORT}/?t={PHONE_KEY}", False
    return None, False


def restore_link():
    """Turns back on the iPhone link that was on when SamDownloader last ran."""
    mode = load_settings()["link"]
    if mode in ("wifi", "online"):
        _start_phone_server()
    if mode == "online":
        with _tunnel_lock:
            _start_tunnel()


def _answers(url):
    """True if SamDownloader answers at url, False if something else answers (e.g. the relay's
    "computer is offline" page), None if nothing could be reached at all."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SamDownloader"})
        with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 - our relay / tunnel
            return bool(r.headers.get("X-SamDownloader"))
    except urllib.error.HTTPError as e:
        return bool(e.headers.get("X-SamDownloader"))
    except Exception:  # noqa: BLE001 - no connection / name not found
        return None


def _link_alive():
    """Whether phones can really reach this computer through the online link. False only when
    the internet works but the link doesn't, so a bad connection never counts as a dead link."""
    if _relay["ok"]:  # the way the iPhone comes in: relay -> tunnel -> here
        alive = _answers(f"{RELAY_URL}/p/{_relay_identity()['id']}/manifest.webmanifest")
        if alive is not None:
            return alive
    if _answers(f"{_tunnel['url']}/manifest.webmanifest"):
        return True
    return False if _answers(RELAY_URL or "https://www.cloudflare.com") is not None else None


HEALTH_EVERY = 60  # seconds between checks that the online link really works
HEALTH_FAILS = 3  # failed checks in a row before the link is rebuilt


def _watchdog():
    fails, checked, last = 0, time.time(), time.time()
    while True:
        time.sleep(20)
        now = time.time()
        woke = now - last > 120  # the computer slept: the old tunnel is usually gone
        last = now
        try:
            if load_settings()["link"] != "online":
                fails = 0
                continue
            if not (_tunnel["proc"] and _tunnel["proc"].poll() is None):
                print("online link dropped - reconnecting", flush=True)
                _start_phone_server()
                with _tunnel_lock:
                    _start_tunnel()
                fails, checked = 0, time.time()
                continue
            # cloudflared can keep running while Cloudflare has dropped its address (after sleep
            # or a long outage): check the link end to end and rebuild it if it's dead.
            if _tunnel["url"] and (woke or now - checked >= HEALTH_EVERY):
                checked = now
                alive = _link_alive()
                fails = 0 if alive in (True, None) else fails + 1
                if fails >= HEALTH_FAILS or (woke and alive is False):
                    print("online link stopped answering - rebuilding it", flush=True)
                    with _tunnel_lock:
                        _stop_tunnel()
                        _start_tunnel()
                    fails, checked = 0, time.time()
                    continue
            if _tunnel["url"] and RELAY_URL and (not _relay["ok"] or time.time() - _relay["at"] > 6 * 3600):
                _relay_register(_tunnel["url"])  # retry a failed registration; keep it fresh
        except Exception as e:  # noqa: BLE001 - try again next round
            print("watchdog:", e, flush=True)


def start_background_services():
    threading.Thread(target=restore_link, daemon=True).start()
    threading.Thread(target=_watchdog, daemon=True).start()


@app.get("/api/link")
def link_status():
    """The iPhone link that's on now (it changes when the online link reconnects)."""
    url, online = current_link()
    return _link_response(url, online=online, permanent=bool(online and permanent_link())) if url else jsonify(url=None)


@app.get("/api/desktop/settings")
def desktop_settings():
    return jsonify(dict(load_settings(), available=DESKTOP is not None))


@app.post("/api/desktop/settings")
def desktop_settings_save():
    body = request.json or {}
    changes = {k: bool(body[k]) for k in ("background", "autostart") if k in body}
    if "autostart" in changes and DESKTOP is not None:
        error = DESKTOP.set_autostart(changes["autostart"])
        if error:
            return jsonify(error=error), 500
    return jsonify(dict(save_settings(**changes), available=DESKTOP is not None))


@app.post("/api/desktop/show")
def desktop_show():
    """A second copy of the app (double-clicked while this one runs in the tray) asks this one
    to show its window instead of starting again."""
    if DESKTOP is not None:
        DESKTOP.show()
    return jsonify(ok=True)


@app.get("/api/update")
def update_status():
    """Is there a newer SamDownloader? (see updater.py)"""
    if not is_local():
        return jsonify(available=False)
    return jsonify(updater.status())


@app.post("/api/update/install")
def update_install():
    return jsonify(updater.install())


@app.post("/api/update/page")
def update_page():
    webbrowser.open(updater.PAGE)
    return jsonify(ok=True)


@app.get("/manifest.webmanifest")
def manifest():
    # Through the permanent link the Home Screen app must start at /p/<id> on the relay, so it
    # keeps finding this computer after the tunnel's address changes.
    relay = request.headers.get("X-SamDL-Relay", "")
    start = relay if re.fullmatch(r"/p/[A-Za-z0-9_-]{10,40}", relay) else "/"
    return jsonify(
        name="SamDownloader", short_name="SamDownloader", display="standalone",
        start_url=f"{start}?t={PHONE_KEY}", background_color="#0f1020", theme_color="#0f1020",
        icons=[{"src": "/apple-touch-icon.png", "sizes": "512x512", "type": "image/png"}],
    )


@app.get("/apple-touch-icon.png")
def touch_icon():
    return send_file(os.path.join(RES_DIR, "assets", "icon-square.png"), mimetype="image/png")


@app.route("/")
def index():
    # Only the app's own window gets LOCAL_TOKEN; phones (which use the phone key) never see it.
    token = LOCAL_TOKEN if is_local() else ""
    if IS_IOS:
        return render_template("ios.html", sites=SITES, token=token)
    return render_template("index.html", download_dir=DOWNLOAD_DIR, phone=not is_local(), ios=IS_IOS,
                           online="Cf-Connecting-Ip" in request.headers, token=token)


@app.post("/api/info")
def info():
    url = (request.json or {}).get("url", "").strip()
    if not url:
        return jsonify(error="Please paste a link first."), 400
    host = urlparse(url if "://" in url else "https://" + url).netloc.lower().removeprefix("www.")
    on = lambda domains: any(host == d or host.endswith("." + d) for d in domains)  # noqa: E731
    trailer = on(TRAILER_SITES)
    if on(DRM_SITES) and not trailer:
        return jsonify(error=DRM_MESSAGE), 400
    telegram = telegram_dl.is_telegram(url)
    if telegram and not telegram_dl.parse_link(url):
        return jsonify(error=telegram_dl.NOT_A_POST), 400
    if telegram and TG.signed_in():
        try:
            return telegram_info(url)
        except Exception as e:  # noqa: BLE001
            msg, action = friendly_error(e, url) if isinstance(e, telegram_dl.TelegramError) else (
                telegram_dl.friendly(e), None)
            return jsonify(error=msg, action=action), 400
    spotify = None
    url = resolve_link(url)
    try:
        spotify = spotify_track(url)
        if spotify:
            url = find_on_youtube(spotify)
        with yt_dlp.YoutubeDL(link_opts(url, base_opts())) as ydl:
            data = ydl.extract_info(url, download=False)
    except SpotifyError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:  # noqa: BLE001
        if trailer:
            return jsonify(error=DRM_MESSAGE), 400
        if is_photo_post_error(e, url):
            try:
                return photo_info(url)
            except Exception as e2:  # noqa: BLE001
                e = e2
        msg, action = friendly_error(e, url)
        return jsonify(error=msg, action=action), 400

    if data and data.get("_type") == "playlist":
        data = next((e for e in data.get("entries") or [] if e), None)
    if not data:  # e.g. a Telegram post its website doesn't show
        if telegram:
            return jsonify(error=TELEGRAM_HIDDEN, action="login:telegram"), 400
        return jsonify(error="No video was found at this link."), 400

    formats = data.get("formats") or [data]
    top = max((resolution(f) or 0 for f in formats if f.get("vcodec") != "none"), default=0)
    choices = ["best"] + [str(q) for q in VIDEO_QUALITIES if q < top * 0.95]
    if top == 0:
        choices = ["best"]  # audio-only or unknown resolution
    options = []
    for q in choices + ["mp3"]:
        picked = pick_formats(data, q)
        res = max((resolution(f) or 0 for f in picked), default=0)
        duration = data.get("duration")
        if q == "mp3" and not IS_IOS:
            # Converted at 320 kbps, so size depends only on length.
            size = int(320_000 / 8 * duration) if duration else None
        else:
            size = estimate_size(picked, duration)
        audio_label = "M4A Audio" if IS_IOS else "MP3 Audio"
        options.append({
            "key": q,
            "kind": "mp3" if q == "mp3" else "mp4",
            "label": audio_label if q == "mp3" else (f"{res}p" if res else "Trailer" if trailer else "Best"),
            "hd": q != "mp3" and res >= 720,
            "size": size,
        })
    # Drop duplicates (e.g. "best" and "1080" picking the same file).
    seen, unique = set(), []
    for o in options:
        if (o["kind"], o["label"]) not in seen:
            seen.add((o["kind"], o["label"]))
            unique.append(o)
    mp4 = [o for o in unique if o["kind"] == "mp4"]
    default = next((o["key"] for o in mp4 if o["label"] == f"{DEFAULT_QUALITY}p"), mp4[0]["key"] if mp4 else "mp3")
    note = None
    title = data.get("title") or "Video"
    save_name = None
    if spotify:
        default = "mp3"  # it's a song
        title = f"{', '.join(spotify['artists'])} - {spotify['name']}"
        note = (f"Spotify songs are copy-protected, so SamDownloader found the same song on YouTube: "
                f"\"{data.get('title')}\" by {data.get('channel') or data.get('uploader')}.")
    elif trailer:
        # Page title is like "Watch Alpha | Netflix" or "Watch Money Heist | Netflix Official Site (1)".
        name = re.sub(r"\s*\(\d+\)$", "", title)
        name = re.sub(r"^Watch\s+|\s*\|.*$", "", name).strip() or "Netflix"
        title = save_name = f"{name} - Official Trailer"
        note = ("Netflix movies and episodes are copy-protected (DRM), so they can't be downloaded. "
                "This is the official trailer Netflix shares publicly.")

    return jsonify(
        download_url=url,  # for Spotify links this is the YouTube match
        note=note,
        save_name=save_name,
        title=title,
        thumbnail=(spotify and spotify["cover"]) or data.get("thumbnail"),
        duration=data.get("duration"),
        uploader=data.get("uploader") or data.get("channel") or "",
        site=data.get("extractor_key") or "",
        max_height=top or None,
        options=unique,
        default=default,
    )


def photo_info(url):
    """/api/info's answer for an Instagram post made of photos (one or a carousel)."""
    data, media = instagram_media(url)
    if not media:
        return jsonify(error="No photo or video was found in this post."), 400
    channel = data.get("channel") or data.get("uploader") or ""
    thumb = next((m["url"] for m in media if m["kind"] == "photo"), None) or data.get("thumbnail")
    return jsonify(
        download_url=url, note=None, save_name=None,
        title=f"Post by {channel}" if channel else (data.get("title") or "Instagram post"),
        thumbnail=thumb, duration=None, uploader=data.get("uploader") or channel, site="Instagram",
        max_height=None, options=[{"key": "photo", "kind": "photo", "label": media_label(media), "hd": False, "size": None}],
        default="photo",
    )


def pick_formats(info, quality):
    """The formats yt-dlp would download for this quality (no network access)."""
    opts = quality_opts(quality)
    formats = [dict(f) for f in info.get("formats") or []]
    if not formats:
        return [info]
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "format_sort": opts.get("format_sort", [])}) as ydl:
            ctx = {"formats": formats, "_format_sort_fields": info.get("_format_sort_fields")}
            ydl.sort_formats(ctx)
            selector = ydl.build_format_selector(opts["format"])
            chosen = next(iter(selector({
                "formats": ctx["formats"],
                "has_merged_format": any("none" not in (f.get("acodec"), f.get("vcodec")) for f in formats),
                "incomplete_formats": (all(f.get("vcodec") == "none" for f in formats)
                                       or all(f.get("acodec") == "none" for f in formats)),
            })), None)
    except Exception:  # noqa: BLE001
        return []
    if not chosen:
        return []
    return chosen.get("requested_formats") or [chosen]


def estimate_size(formats, duration):
    total = 0
    for f in formats:
        size = f.get("filesize") or f.get("filesize_approx")
        if not size and f.get("tbr") and duration:
            size = f["tbr"] * 1000 / 8 * duration
        total += size or 0
    return int(total) or None


# ------------------------------------------------------------------ download history
# Every finished download is remembered (newest first, with date and time), so it can be found
# again later - and downloaded again from its link if the file was deleted. Stored encrypted
# like the logins, since it shows what was downloaded. Kept on this device only.

HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
HISTORY_MAX = 2000
_history_lock = threading.Lock()


def _history_items():
    try:
        items = json.loads(secure_store.read_text(HISTORY_FILE) or "[]")
        return items if isinstance(items, list) else []
    except ValueError:
        return []


def _history_write(items):
    secure_store.write_text(HISTORY_FILE, json.dumps(items[:HISTORY_MAX]))


def history_add(meta, url, quality, path, paths=None):
    meta = meta or {}
    thumb = str(meta.get("thumbnail") or "")
    entry = {
        "id": uuid.uuid4().hex,
        "time": time.time(),
        "link": str(meta.get("link") or url)[:2000],  # what the user pasted: used to download again
        "title": str(meta.get("title") or os.path.basename(path))[:300],
        "thumbnail": thumb if len(thumb) < 300_000 else "",  # Telegram thumbnails are inline images
        "site": str(meta.get("site") or urlparse(url).netloc.removeprefix("www."))[:60],
        "quality": quality,
        "quality_label": str(meta.get("quality_label") or "")[:60],
        "filename": os.path.basename(path),
        "path": path,
    }
    if len(paths or []) > 1:  # a post with several photos
        entry["paths"] = paths
    try:
        entry["size"] = os.path.getsize(path)
    except OSError:
        entry["size"] = 0
    with _history_lock:
        _history_write([entry] + _history_items())


def _history_paths(e):
    """The entry's files that still exist (several for a post with several photos)."""
    return [p for p in e.get("paths") or [e.get("path")] if p and os.path.isfile(p)]


def _send_nth(paths):
    """Sends the file ?n=0,1,2... asks for (phones save a post's photos one by one)."""
    n = request.args.get("n", 0, type=int)
    if not 0 <= n < len(paths):
        return "File not found", 404
    return send_file(paths[n], as_attachment=True, download_name=os.path.basename(paths[n]))


@app.get("/api/history")
def history_list():
    out = []
    for e in _history_items():
        item = dict(e, exists=bool(e.get("path")) and os.path.isfile(e["path"]))
        item["count"] = len(_history_paths(e))
        if not IS_IOS:
            item.pop("path", None)  # the iOS host saves/shares by path; nobody else needs it
            item.pop("paths", None)
        out.append(item)
    return jsonify(items=out)


@app.post("/api/history/remove")
def history_remove():
    """Removes entries from the history (the downloaded files stay where they are)."""
    body = request.json or {}
    with _history_lock:
        items = [] if body.get("all") else [e for e in _history_items() if e.get("id") != body.get("id")]
        _history_write(items)
    return jsonify(ok=True)


def _history_entry(entry_id):
    e = next((e for e in _history_items() if e.get("id") == entry_id), None)
    return e if e and e.get("path") and os.path.isfile(e["path"]) else None


@app.post("/api/history/open")
def history_open():
    """Opens a downloaded file that's still on this computer."""
    e = _history_entry((request.json or {}).get("id"))
    if not e:
        return jsonify(error="This file isn't on this computer any more - use Download again."), 404
    if IS_WINDOWS:
        os.startfile(e["path"])  # noqa: S606 - a file SamDownloader saved
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", e["path"]])
    return jsonify(ok=True)


@app.get("/api/history/file/<entry_id>")
def history_file(entry_id):
    """The file again, for phones using the iPhone link (Save to iPhone)."""
    e = _history_entry(entry_id)
    if not e:
        return "This file isn't on the computer any more - use Download again.", 404
    return _send_nth(_history_paths(e))


def run_download(job_id, url, quality, save_name=None, meta=None):
    job = jobs[job_id]
    parts = {}  # filename -> [downloaded, total]  (video and audio download separately)

    def hook(d):
        if job.get("cancel"):
            raise yt_dlp.utils.DownloadCancelled("Cancelled")
        if d["status"] == "downloading":
            parts[d.get("filename")] = [d.get("downloaded_bytes") or 0,
                                        d.get("total_bytes") or d.get("total_bytes_estimate") or 0]
            info = d.get("info_dict") or {}
            n_parts = max(len(info.get("requested_formats") or [None]), 1)
            done = sum(p[0] for p in parts.values())
            total = sum(p[1] for p in parts.values())
            # Not-yet-started parts: use yt-dlp's size estimate so the bar never jumps back.
            if len(parts) < n_parts:
                total += sum((f.get("filesize") or f.get("filesize_approx") or 0)
                             for f in (info.get("requested_formats") or [])[len(parts):])
            total = job.get("expected_total") or total  # iOS downloads parts one by one
            percent = round(min(done * 100 / total, 99.9), 1) if total else 0
            job.update(
                status="downloading",
                # Size estimates get corrected mid-download; never let the bar move backwards.
                percent=max(percent, job.get("percent", 0)),
                speed=d.get("_speed_str", "").strip(),
                eta=d.get("_eta_str", "").strip() if len(parts) >= n_parts else "",
            )

    def post_hook(d):
        if d["status"] == "started":
            job.update(status="processing", percent=100, speed="", eta="")

    url = resolve_link(url)
    opts = link_opts(url, base_opts())
    opts.update(quality_opts(quality))
    # Resolution goes in the name (when known) so a 720p download never reuses a 1080p file.
    base = "%(title).150B [%(id)s]"
    if save_name:
        base = re.sub(r'[\\/:*?"<>|]+', " ", save_name).strip()[:150].replace("%", "%%")
    res = "" if quality == "mp3" else "%(height& {}p|)s"
    opts["outtmpl"] = os.path.join(DOWNLOAD_DIR, base + res + ".%(ext)s")
    opts["progress_hooks"] = [hook]
    opts["postprocessor_hooks"] = [post_hook]

    try:
        paths = None
        if quality == "photo":  # an Instagram post made of photos
            paths = _download_media(job, url, save_name)
            path = paths[0]
        elif quality.startswith(("tg:", "tg-mp3:")):
            path = _telegram_download(job, url, quality)
        elif IS_IOS:
            path = _ios_download(job, url, opts)
        else:
            with yt_dlp.YoutubeDL(opts) as ydl:
                data = ydl.extract_info(url, download=True)
                if data and data.get("_type") == "playlist":
                    data = next((e for e in data.get("entries") or [] if e), None)
                if not data or not data.get("requested_downloads"):
                    raise RuntimeError("Nothing was downloaded from this link.")
                path = data["requested_downloads"][0]["filepath"]
        job.update(status="done", percent=100, filepath=path, filename=os.path.basename(path),
                   filepaths=paths or [path], count=len(paths or [path]))
        try:
            history_add(meta, url, quality, path, paths)
        except Exception as e:  # noqa: BLE001 - the download itself worked
            print("couldn't add to history:", e, flush=True)
    except Exception as e:  # noqa: BLE001
        if job.get("cancel") or isinstance(e, telegram_dl.Cancelled):
            _remove_partial(parts)
            job.update(status="cancelled", percent=0, speed="", eta="")
            return
        msg, action = friendly_error(e, url)
        job.update(status="error", error=msg, action=action)


def _remove_partial(parts):
    """Deletes what a cancelled download left behind."""
    for name in parts:
        for path in (name, name + ".part", name + ".ytdl"):
            if path and os.path.isfile(path):
                try:
                    os.remove(path)
                except OSError:
                    pass


# ------------------------------------------------------------------ telegram
# Public posts are read from Telegram's website by yt-dlp. Posts it hides ("Please open
# Telegram to view this post") and private channels need the user's Telegram account:
# Accounts -> Telegram signs in with a QR code or the phone number (see telegram_dl.py).

TELEGRAM_HIDDEN = ("Telegram only shows this post in the Telegram app (it does this for big videos, sensitive "
                   "media and private or protected channels). Sign in to Telegram once in Accounts and try again.")


def _ffmpeg():
    path = os.path.join(BIN_DIR, "ffmpeg" + EXE)
    return path if os.path.isfile(path) else shutil.which("ffmpeg")


def telegram_info(url):
    d = TG.info(url)
    options, top = [], 0
    for o in d["options"]:
        res = min(o["width"] or 0, o["height"] or 0) or (o["height"] or 0)
        top = max(top, res if d["kind"] == "video" else 0)
        label = {"video": f"{res}p" if res else "Original", "audio": "Original audio", "photo": "Photo"}.get(
            d["kind"], f"{o['ext'].upper()} file")
        options.append({"key": "tg:" + o["key"], "kind": "mp3" if d["kind"] == "audio" else "mp4",
                        "label": label, "hd": d["kind"] == "video" and res >= 720, "size": o["size"]})
    if d["kind"] == "video" and not IS_IOS and _ffmpeg():
        # The smallest copy has the same sound and downloads fastest.
        options.append({"key": "tg-mp3:" + d["options"][-1]["key"], "kind": "mp3", "label": "MP3 Audio", "hd": False,
                        "size": int(320_000 / 8 * d["duration"]) if d["duration"] else None})
    note = {"photo": "This Telegram post is a photo.",
            "file": f"This Telegram post is a file: {d.get('filename') or d['options'][0]['ext'].upper()}."}.get(d["kind"])
    return jsonify(
        download_url=url, note=note, save_name=None, title=d["title"],
        thumbnail=telegram_dl.thumb_data_url(d["thumbnail"]), duration=d["duration"], uploader=d["uploader"],
        site="Telegram", max_height=top or None, options=options, default=options[0]["key"],
    )


def _telegram_download(job, url, quality):
    kind, key = quality.split(":", 1)
    start = time.time()

    def progress(done, total):
        speed = done / max(time.time() - start, 0.1)
        eta = int((total - done) / speed) if total and speed else 0
        percent = round(min(done * 100 / total, 99.9), 1) if total else 0
        job.update(status="downloading", percent=max(percent, job.get("percent", 0)),
                   speed=f"{speed / 1048576:.2f}MiB/s", eta=f"{eta // 60:02d}:{eta % 60:02d}" if eta else "")

    path = TG.download(url, key, DOWNLOAD_DIR, progress, lambda: job.get("cancel"))
    if kind == "tg-mp3":
        job.update(status="processing", percent=100, speed="", eta="")
        out = os.path.splitext(path)[0] + ".mp3"
        try:
            subprocess.run([_ffmpeg(), "-y", "-v", "error", "-i", path, "-vn", "-c:a", "libmp3lame", "-b:a", "320k", out],
                           check=True, capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0)
        except subprocess.CalledProcessError as e:
            raise RuntimeError("This video has no sound to turn into MP3.") from e
        finally:
            os.remove(path)
        path = out
    return path


def _ios_download(job, url, opts):
    """iOS has no ffmpeg: download the chosen video and audio formats one by one, then
    have the Swift host join them with AVFoundation (a lossless copy into MP4)."""
    with yt_dlp.YoutubeDL(dict(opts, progress_hooks=[])) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("_type") == "playlist" and info.get("entries"):
        info = next(e for e in info["entries"] if e)
    parts = info.get("requested_formats") or [info]
    if len(parts) == 1:
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(info["webpage_url"], download=True)
        return data["requested_downloads"][0]["filepath"]

    job["expected_total"] = sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in parts) or None
    final = yt_dlp.YoutubeDL(opts).prepare_filename(dict(info, ext="mp4"))
    stem = os.path.splitext(final)[0]
    files = []
    for f in parts:
        part_opts = dict(opts, format=f["format_id"], outtmpl=f"{stem}.part-{f['format_id']}.%(ext)s")
        part_opts.pop("format_sort", None)
        with yt_dlp.YoutubeDL(part_opts) as ydl:
            data = ydl.extract_info(info["webpage_url"], download=True)
        files.append(data["requested_downloads"][0]["filepath"])
    job.update(status="processing", percent=100, speed="", eta="")
    video, audio = (files if parts[0].get("vcodec") != "none" else files[::-1])
    try:
        ios_merge(video, audio, final)
    finally:
        for p in files:
            if os.path.exists(p):
                os.remove(p)
    return final


def ios_merge(video, audio, out):
    """Calls the AVFoundation merger the Swift host passes in SAMDL_MERGE_FN."""
    import ctypes
    addr = int(os.environ["SAMDL_MERGE_FN"])
    merge = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p)(addr)
    if merge(video.encode(), audio.encode(), out.encode()) != 0 or not os.path.exists(out):
        raise RuntimeError("Couldn't join the video and audio on this iPhone.")


@app.errorhandler(Exception)
def api_crash(e):
    """Unexpected errors still answer in JSON, so the page shows a message instead of
    "Unexpected token '<' ... is not valid JSON"."""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return (jsonify(error=e.description or e.name), e.code) if request.path.startswith("/api/") else e
    app.logger.exception("Unhandled error on %s", request.path)
    return jsonify(error=f"Something went wrong ({str(e)[:200] or type(e).__name__}). Please try again."), 500


@app.post("/api/download")
def download():
    body = request.json or {}
    url = body.get("url", "").strip()
    if not url:
        return jsonify(error="Please paste a link first."), 400
    job_id = uuid.uuid4().hex
    jobs[job_id] = {"status": "starting", "percent": 0}
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else None  # title etc. for the history
    threading.Thread(target=run_download, args=(job_id, url, body.get("quality", "best"), body.get("save_name"), meta),
                     daemon=True).start()
    return jsonify(job_id=job_id)


@app.post("/api/cancel/<job_id>")
def cancel(job_id):
    job = jobs.get(job_id)
    if job and job.get("status") not in ("done", "error", "cancelled"):
        job["cancel"] = True
    return jsonify(ok=True)


@app.get("/api/progress/<job_id>")
def progress(job_id):
    job = jobs.get(job_id)
    if not job:
        return jsonify(error="Unknown job"), 404
    hidden = {"expected_total", "cancel"} | (set() if IS_IOS else {"filepath", "filepaths"})  # the iOS host saves by path
    return jsonify({k: v for k, v in job.items() if k not in hidden})


@app.get("/api/file/<job_id>")
def get_file(job_id):
    job = jobs.get(job_id)
    if not job or job.get("status") != "done":
        return "Not ready", 404
    return _send_nth(job.get("filepaths") or [job["filepath"]])


@app.get("/api/accounts")
def accounts():
    tg = TG.status()
    return jsonify(
        can_sign_in=(LOGIN_HANDLER is not None or IS_IOS) and is_local(),
        telegram_sign_in=is_local(),  # signs in inside the page, so it works in any browser
        accounts=[{"key": k, "name": s["name"], "signed_in": signed_in(k)} for k, s in SITES.items()]
        + [{"key": "telegram", "name": "Telegram", "signed_in": tg["signed_in"], "user": tg["name"]}],
    )


def _telegram_status(status=None):
    status = dict(status or TG.status())
    if status.get("qr_url"):
        qr = qrcode.make(status["qr_url"], image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
        status["qr"] = qr.to_string(encoding="unicode")
    return status


def _telegram_call(fn, *args):
    try:
        status = fn(*args)
    except Exception as e:  # noqa: BLE001
        msg = str(e) if isinstance(e, telegram_dl.TelegramError) else telegram_dl.friendly(e)
        return jsonify({**_telegram_status(), "error": msg}), 400
    return jsonify(_telegram_status(status))


@app.get("/api/telegram/status")
def telegram_status():
    return jsonify(_telegram_status())


@app.post("/api/telegram/config")
def telegram_config():
    body = request.json or {}
    return _telegram_call(lambda: TG.set_creds(body.get("api_id", ""), body.get("api_hash", "")) or TG.status())


@app.post("/api/telegram/qr")
def telegram_qr():
    return _telegram_call(TG.start_qr)


@app.post("/api/telegram/phone")
def telegram_phone():
    return _telegram_call(TG.send_code, (request.json or {}).get("phone", ""))


@app.post("/api/telegram/code")
def telegram_code():
    return _telegram_call(TG.submit_code, (request.json or {}).get("code", ""))


@app.post("/api/telegram/password")
def telegram_password():
    return _telegram_call(TG.submit_password, (request.json or {}).get("password", ""))


@app.post("/api/telegram/cancel")
def telegram_cancel():
    TG.cancel_login()
    return jsonify(_telegram_status())


@app.post("/api/telegram/logout")
def telegram_logout():
    TG.logout()
    return jsonify(_telegram_status())


@app.post("/api/login")
def login():
    key = (request.json or {}).get("site")
    if key not in SITES:
        return jsonify(error="Unknown site"), 400
    if LOGIN_HANDLER is None:
        return jsonify(error="Signing in is available in the SamDownloader Windows app."), 400
    LOGIN_HANDLER(key)
    return jsonify(ok=True)


@app.post("/api/cookies")
def save_cookies():
    """iPhone app: cookies from its in-app sign-in page (see ios/SamDownloader/WebView.swift)."""
    body = request.json or {}
    key, cookies = body.get("site"), body.get("cookies") or []
    if key not in SITES:
        return jsonify(error="Unknown site"), 400
    save_site_cookies(key, cookies)
    return jsonify(ok=True, signed_in=signed_in(key))


@app.post("/api/logout")
def logout():
    key = (request.json or {}).get("site")
    if key in SITES:
        sign_out(key)
    return jsonify(ok=True)


@app.get("/api/storage")
def storage():
    files = [e for e in os.scandir(DOWNLOAD_DIR) if e.is_file()]
    return jsonify(files=len(files), bytes=sum(e.stat().st_size for e in files))


@app.post("/api/storage/clear")
def storage_clear():
    if any(j.get("status") in ("starting", "downloading", "processing") for j in jobs.values()):
        return jsonify(error="Wait for the download to finish first."), 409
    removed = 0
    for e in os.scandir(DOWNLOAD_DIR):
        if e.is_file():
            try:
                os.remove(e.path)
                removed += 1
            except OSError:
                pass
    return jsonify(ok=True, removed=removed)


@app.post("/api/open-folder")
def open_folder():
    if IS_WINDOWS:
        os.startfile(DOWNLOAD_DIR)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", DOWNLOAD_DIR])
    return jsonify(ok=True)


if __name__ == "__main__":
    port = 5000
    print(f"\n  SamDownloader running at http://127.0.0.1:{port}")
    print(f"  Files are saved to: {DOWNLOAD_DIR}\n")
    threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
