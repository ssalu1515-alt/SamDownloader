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


# ------------------------------------------------------------------ background mode
# Closing the window keeps SamDownloader running in the tray (Windows) / menu bar (Mac), so the
# iPhone link keeps working; it can also start with the computer (--background: no window).

BACKGROUND_START = "--background" in sys.argv
INSTANCE_FILE = os.path.join(core.DATA_DIR, "instance")  # port + secret of the running copy
QUITTING = threading.Event()


def _hand_over_to_running_copy():
    """True when another SamDownloader already runs; it's asked to show its window."""
    import json
    import urllib.request
    import secure_store
    try:
        info = json.loads(secure_store.read_text(INSTANCE_FILE) or "{}")
        base = f"http://127.0.0.1:{int(info['port'])}"
        if BACKGROUND_START:  # started with the computer: only make sure one copy runs
            req = urllib.request.Request(f"{base}/api/desktop/settings")
        else:
            req = urllib.request.Request(f"{base}/api/desktop/show", data=b"{}", method="POST", headers={
                "Content-Type": "application/json", "X-SamDL-Token": info["token"]})
        with urllib.request.urlopen(req, timeout=3) as r:  # noqa: S310 - our own local server
            return r.status == 200 and (not BACKGROUND_START or r.headers.get_content_type() == "application/json")
    except Exception:  # noqa: BLE001 - nothing running (or a stale file)
        return False


def _remember_instance(port):
    import json
    import secure_store
    secure_store.write_text(INSTANCE_FILE, json.dumps({"port": port, "token": core.LOCAL_TOKEN}))


def _autostart_command():
    if getattr(sys, "frozen", False):
        return [sys.executable, "--background"]
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return [pythonw if os.path.isfile(pythonw) else sys.executable, os.path.abspath(__file__), "--background"]


def set_autostart(on):
    """Starts SamDownloader (without a window) when the user logs in. Returns an error or None."""
    try:
        if sys.platform == "win32":
            import subprocess
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                 0, winreg.KEY_SET_VALUE)
            with key:
                if on:
                    winreg.SetValueEx(key, "SamDownloader", 0, winreg.REG_SZ, subprocess.list2cmdline(_autostart_command()))
                else:
                    try:
                        winreg.DeleteValue(key, "SamDownloader")
                    except FileNotFoundError:
                        pass
        elif sys.platform == "darwin":
            import plistlib
            path = os.path.expanduser("~/Library/LaunchAgents/com.samdownloader.app.plist")
            if on:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    plistlib.dump({"Label": "com.samdownloader.app", "ProgramArguments": _autostart_command(),
                                   "RunAtLoad": True, "ProcessType": "Interactive"}, f)
            elif os.path.exists(path):
                os.remove(path)
        else:
            return "Starting with the computer isn't available here."
    except OSError as e:
        return f"Couldn't change the start-up setting ({e})."
    return None


class Desktop:
    """What app.py's /api/desktop/* endpoints call."""

    def __init__(self):
        self.window = None
        self.tray = None
        self.hint_shown = False

    def show(self):
        if self.window:
            self.window.show()
            try:
                self.window.restore()
            except Exception:  # noqa: BLE001 - not minimized
                pass

    set_autostart = staticmethod(set_autostart)

    def quit(self):
        QUITTING.set()
        if self.tray:
            self.tray.stop()
        if self.window:
            self.window.destroy()

    def on_closing(self):
        """Hide to the tray instead of quitting, unless the user chose Quit or turned this off."""
        if QUITTING.is_set() or not self.tray or not core.load_settings()["background"]:
            QUITTING.set()
            return True
        threading.Thread(target=self.window.hide, daemon=True).start()
        if not self.hint_shown:
            self.hint_shown = True
            try:
                where = "menu bar" if sys.platform == "darwin" else "tray (bottom-right, next to the clock)"
                self.tray.notify(f"SamDownloader is still running in the {where}, so the iPhone link keeps "
                                 "working. Right-click the icon to quit.", "SamDownloader")
            except Exception:  # noqa: BLE001 - notifications not supported
                pass
        return False


def _start_tray(desktop):
    """Tray / menu-bar icon. Returns None if this system can't show one (then closing quits)."""
    try:
        import pystray
        from PIL import Image

        def link_text(_item):
            url, online = core.current_link()
            return ("iPhone link: on (anywhere)" if online else "iPhone link: on (same Wi-Fi)") if url else "iPhone link: off"

        icon = pystray.Icon(
            "SamDownloader", Image.open(os.path.join(core.RES_DIR, "assets", "icon-square.png")), "SamDownloader",
            pystray.Menu(
                pystray.MenuItem("Open SamDownloader", lambda: desktop.show(), default=True),
                pystray.MenuItem(link_text, None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit SamDownloader", lambda: desktop.quit()),
            ))
        icon.run_detached()
        return icon
    except Exception as e:  # noqa: BLE001
        print("no tray icon:", e, flush=True)
        return None


def _mac_quit_means_quit():
    """On a Mac, Cmd+Q / Quit from the menu must really quit even though closing the window only
    hides it: mark the quit before pywebview asks the window whether it may close."""
    if sys.platform != "darwin":
        return True
    try:
        import Foundation
        from webview.platforms import cocoa

        def should_terminate(self, app):
            QUITTING.set()
            ok = all(cocoa.BrowserView.should_close(i.pywebview_window)
                     for i in list(cocoa.BrowserView.instances.values()))
            return Foundation.YES if ok else Foundation.NO

        cocoa.BrowserView.AppDelegate.applicationShouldTerminate_ = should_terminate
        return True
    except Exception as e:  # noqa: BLE001 - then closing the window quits, as before
        print("menu-bar mode unavailable:", e, flush=True)
        return False


def main():
    if _hand_over_to_running_copy():
        return
    port = free_port()
    threading.Thread(
        target=lambda: app.run(host="127.0.0.1", port=port, debug=False, threaded=True),
        daemon=True,
    ).start()
    _remember_instance(port)
    desktop = Desktop()
    core.DESKTOP = desktop
    core.updater.QUIT_HANDLER = desktop.quit  # updates close the window cleanly before installing
    core.start_background_services()  # brings back the iPhone link, reconnects it if it drops
    desktop.window = webview.create_window(
        "SamDownloader - HD Video & Status Downloader",
        f"http://127.0.0.1:{port}",
        width=900, height=760, min_size=(480, 600),
        background_color="#0f1020",
        hidden=BACKGROUND_START,
    )
    desktop.window.events.closing += desktop.on_closing
    if _mac_quit_means_quit():
        desktop.tray = _start_tray(desktop)
    if desktop.tray is None and BACKGROUND_START:
        desktop.window.hidden = False  # no tray to reopen it from: show the window after all
    webview.start()
    if desktop.tray:
        desktop.tray.stop()


if __name__ == "__main__":
    main()
