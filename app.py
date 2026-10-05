"""SamDownloader - paste a link, get the video in HD.

Powered by yt-dlp (supports YouTube, Instagram, Facebook, TikTok, Snapchat,
LinkedIn, X/Twitter, Pinterest, Reddit, Vimeo, Dailymotion and 1800+ more).
"""
import os
import shutil
import sys
import threading
import json
import re
import urllib.request
import uuid
import webbrowser
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file
import yt_dlp

FROZEN = getattr(sys, "frozen", False)
# Bundled resources (templates, ffmpeg) live in _MEIPASS when packaged as .exe;
# user files (cookies.txt) live next to the .exe / script.
RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
BASE_DIR = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
BIN_DIR = os.path.join(RES_DIR, "bin")  # ffmpeg + qjs (bundled into the .exe)
DOWNLOAD_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "SamDownloader")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SamDownloader")
COOKIE_FILE = os.path.join(DATA_DIR, "cookies.txt")

app = Flask(__name__, template_folder=os.path.join(RES_DIR, "templates"))
jobs = {}  # job_id -> dict(status, percent, speed, eta, filename, error)

VIDEO_QUALITIES = (2160, 1440, 1080, 720, 480, 360)
DEFAULT_QUALITY = 1080


def quality_opts(quality):
    """yt-dlp options for 'mp3', 'best' or a resolution like '1080'.

    Resolution is the video's smaller side (so a vertical 1080x1920 TikTok is 1080p).
    At equal resolution H.264/AAC is preferred: the MP4 plays everywhere (phones,
    WhatsApp, TVs) and merging is a quick copy instead of a re-encode.
    """
    if quality == "mp3":
        return {
            "format": "bestaudio/best",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"}],
        }
    res = f"res:{int(quality)}" if quality.isdigit() else "res"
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
    qjs = os.path.join(BIN_DIR, "qjs.exe")
    if os.path.isfile(qjs):
        runtimes["quickjs"] = {"path": qjs}
    if runtimes:
        opts["js_runtimes"] = runtimes
    if os.path.isfile(os.path.join(BIN_DIR, "ffmpeg.exe")):
        opts["ffmpeg_location"] = BIN_DIR
    # Logins made in the app (or a cookies.txt placed next to the app) let yt-dlp get
    # past YouTube's bot check and download private/login-only posts.
    for cookies in (COOKIE_FILE, os.path.join(BASE_DIR, "cookies.txt")):
        if os.path.isfile(cookies):
            opts["cookiefile"] = cookies
            break
    return opts


def site_for_url(url):
    host = urlparse(url).netloc.lower()
    if "youtu" in host:
        return "youtube"
    for key, site in SITES.items():
        if host == site["domain"] or host.endswith("." + site["domain"]):
            return key
    return None


def friendly_error(err, url=""):
    """Returns (message, action). action is e.g. 'login:youtube' when signing in would fix it."""
    msg = str(err).replace("ERROR: ", "")
    low = msg.lower()
    site = site_for_url(url)
    login = f"login:{site}" if site else None
    if "not a bot" in low or "confirm you" in low:
        return ("YouTube is asking to confirm you're not a bot. This happens when an internet "
                "connection has downloaded a lot. Sign in to YouTube once and try again, "
                "or wait a few hours.", "login:youtube")
    if "[drm]" in low or "drm protection" in low or "drm protected" in low:
        return ("This site protects its videos with DRM (copy protection), so they can't be downloaded. "
                "Netflix, Disney+, Prime Video and Apple Music work this way too."), None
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


def _cookie_lines():
    if not os.path.isfile(COOKIE_FILE):
        return []
    with open(COOKIE_FILE, encoding="utf-8") as f:
        return [ln.rstrip("\n") for ln in f if ln.strip() and (not ln.startswith("#") or ln.startswith("#HttpOnly_"))]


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
        lines = [ln for ln in _cookie_lines() if not _belongs(ln, domain)] + new
        os.makedirs(os.path.dirname(COOKIE_FILE), exist_ok=True)
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            f.write("# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n")


def signed_in(site_key):
    site = SITES[site_key]
    return any(_belongs(ln, site["domain"]) and ln.split("\t")[5:6] == [site["session"]] for ln in _cookie_lines())


def sign_out(site_key):
    with _cookie_lock:
        lines = [ln for ln in _cookie_lines() if not _belongs(ln, SITES[site_key]["domain"])]
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            f.write("# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n")


@app.route("/")
def index():
    return render_template("index.html", download_dir=DOWNLOAD_DIR)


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
    spotify = None
    try:
        spotify = spotify_track(url)
        if spotify:
            url = find_on_youtube(spotify)
        with yt_dlp.YoutubeDL(base_opts()) as ydl:
            data = ydl.extract_info(url, download=False)
    except SpotifyError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:  # noqa: BLE001
        if trailer:
            return jsonify(error=DRM_MESSAGE), 400
        msg, action = friendly_error(e, url)
        return jsonify(error=msg, action=action), 400

    if data.get("_type") == "playlist" and data.get("entries"):
        data = next(e for e in data["entries"] if e)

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
        if q == "mp3":
            # Converted at 320 kbps, so size depends only on length.
            size = int(320_000 / 8 * duration) if duration else None
        else:
            size = estimate_size(picked, duration)
        options.append({
            "key": q,
            "kind": "mp3" if q == "mp3" else "mp4",
            "label": "MP3 Audio" if q == "mp3" else (f"{res}p" if res else "Trailer" if trailer else "Best"),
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


def run_download(job_id, url, quality, save_name=None):
    job = jobs[job_id]
    parts = {}  # filename -> [downloaded, total]  (video and audio download separately)

    def hook(d):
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

    opts = base_opts()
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
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(url, download=True)
            if data.get("_type") == "playlist" and data.get("entries"):
                data = next(e for e in data["entries"] if e)
            path = data["requested_downloads"][0]["filepath"]
        job.update(status="done", percent=100, filepath=path, filename=os.path.basename(path))
    except Exception as e:  # noqa: BLE001
        msg, action = friendly_error(e, url)
        job.update(status="error", error=msg, action=action)


@app.post("/api/download")
def download():
    body = request.json or {}
    url = body.get("url", "").strip()
    if not url:
        return jsonify(error="Please paste a link first."), 400
    job_id = uuid.uuid4().hex
    jobs[job_id] = {"status": "starting", "percent": 0}
    threading.Thread(target=run_download, args=(job_id, url, body.get("quality", "best"), body.get("save_name")),
                     daemon=True).start()
    return jsonify(job_id=job_id)


@app.get("/api/progress/<job_id>")
def progress(job_id):
    job = jobs.get(job_id)
    if not job:
        return jsonify(error="Unknown job"), 404
    return jsonify({k: v for k, v in job.items() if k != "filepath"})


@app.get("/api/file/<job_id>")
def get_file(job_id):
    job = jobs.get(job_id)
    if not job or job.get("status") != "done":
        return "Not ready", 404
    return send_file(job["filepath"], as_attachment=True, download_name=job["filename"])


@app.get("/api/accounts")
def accounts():
    return jsonify(
        can_sign_in=LOGIN_HANDLER is not None,
        accounts=[{"key": k, "name": s["name"], "signed_in": signed_in(k)} for k, s in SITES.items()],
    )


@app.post("/api/login")
def login():
    key = (request.json or {}).get("site")
    if key not in SITES:
        return jsonify(error="Unknown site"), 400
    if LOGIN_HANDLER is None:
        return jsonify(error="Signing in is available in the SamDownloader Windows app."), 400
    LOGIN_HANDLER(key)
    return jsonify(ok=True)


@app.post("/api/logout")
def logout():
    key = (request.json or {}).get("site")
    if key in SITES:
        sign_out(key)
    return jsonify(ok=True)


@app.post("/api/open-folder")
def open_folder():
    os.startfile(DOWNLOAD_DIR)  # Windows
    return jsonify(ok=True)


if __name__ == "__main__":
    port = 5000
    print(f"\n  SamDownloader running at http://127.0.0.1:{port}")
    print(f"  Files are saved to: {DOWNLOAD_DIR}\n")
    threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
