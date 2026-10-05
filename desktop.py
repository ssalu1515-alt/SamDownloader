"""SamDownloader for Windows - native window around the same engine as app.py."""
import os
import socket
import sys
import threading

# A windowed .exe has no console: sys.stdout/stderr are None and any warning
# yt-dlp prints would crash the download. Send them to a log file instead.
if sys.stdout is None or sys.stderr is None:
    if sys.platform == "darwin":
        _log_dir = os.path.expanduser("~/Library/Logs/SamDownloader")
    else:
        _log_dir = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SamDownloader")
    os.makedirs(_log_dir, exist_ok=True)
    _log = open(os.path.join(_log_dir, "log.txt"), "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

import time  # noqa: E402
from email.utils import parsedate_to_datetime  # noqa: E402
from urllib.parse import urlparse  # noqa: E402

import webview  # noqa: E402

import app as core  # noqa: E402
from app import app  # noqa: E402

_login_windows = {}  # site key -> open sign-in window


def _cookie_dicts(simple_cookies):
    """pywebview returns one SimpleCookie per cookie; flatten to plain dicts for app.py."""
    year = time.time() + 365 * 24 * 3600
    out = []
    for sc in simple_cookies or []:
        for name, m in sc.items():
            try:
                expires = parsedate_to_datetime(m["expires"]).timestamp()
            except (TypeError, ValueError, IndexError, OverflowError):
                expires = 0
            out.append({
                "name": name, "value": m.value, "domain": m["domain"], "path": m["path"] or "/",
                # Session cookies come back with no / past expiry; keep them for a year.
                "expires": expires if expires > time.time() else year,
                "secure": bool(m["secure"]), "httponly": bool(m["httponly"]),
            })
    return out


def open_login(site_key):
    """Shows the site's sign-in page; saves the cookies and closes once signed in."""
    if site_key in _login_windows:
        return
    site = core.SITES[site_key]
    win = webview.create_window(f"Sign in to {site['name']} - SamDownloader", site["login"], width=520, height=720)
    _login_windows[site_key] = win
    closed = threading.Event()
    win.events.closed += lambda: (closed.set(), _login_windows.pop(site_key, None))

    def watch():
        while not closed.wait(2):
            try:
                url = win.get_current_url() or ""
                host = urlparse(url).netloc.lower()
                if not (host == site["domain"] or host.endswith("." + site["domain"])):
                    continue  # still on the login provider's pages
                cookies = _cookie_dicts(win.get_cookies())
                if any(c["name"] == site["session"] for c in cookies):
                    core.save_site_cookies(site_key, cookies)
                    win.load_html(
                        "<body style='background:#0f1020;color:#2ecc8f;font:20px Segoe UI;"
                        "display:grid;place-items:center;height:90vh'>"
                        f"Signed in to {site['name']}. You can go back to SamDownloader.</body>"
                    )
                    time.sleep(2)
                    win.destroy()
                    return
            except Exception:  # noqa: BLE001 - window may be closing
                continue

    threading.Thread(target=watch, daemon=True).start()


core.LOGIN_HANDLER = open_login


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    port = free_port()
    threading.Thread(
        target=lambda: app.run(host="127.0.0.1", port=port, debug=False, threaded=True),
        daemon=True,
    ).start()
    webview.create_window(
        "SamDownloader - HD Video & Status Downloader",
        f"http://127.0.0.1:{port}",
        width=900, height=760, min_size=(480, 600),
        background_color="#0f1020",
    )
    webview.start()


if __name__ == "__main__":
    main()
