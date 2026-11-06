"""In-app updates: checks the public downloads page for a newer SamDownloader and installs it.

Every release on github.com/ssalu1515-alt/SamDownloader-downloads carries a version.json
({"version": "1.2.2", "notes": "..."}) next to the installers, so the apps can ask
".../releases/latest/download/version.json" without a GitHub login or API limits.

Windows: downloads the installer, runs it silently and quits; the installer reopens the app.
Mac: downloads the .dmg, and once the app has quit swaps the .app for the new one and reopens it.
Everything else (iPhone, running from source) only shows the download page.
"""
import atexit
import os
import platform
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from telegram_dl import APP_VERSION

REPO = "ssalu1515-alt/SamDownloader-downloads"
# SAMDL_UPDATE_BASE points the updater at a local copy of the release files, for testing.
BASE = (os.environ.get("SAMDL_UPDATE_BASE") or f"https://github.com/{REPO}").rstrip("/")
FEED = f"{BASE}/releases/latest/download/version.json"
PAGE = f"https://github.com/{REPO}/releases/latest"
CHECK_EVERY = 30 * 60  # seconds between checks of the feed

FROZEN = getattr(sys, "frozen", False)
# For testing the update flow: pretend to be an older version.
CURRENT = os.environ.get("SAMDL_PRETEND_VERSION") or APP_VERSION

_lock = threading.Lock()
_state = {"current": CURRENT, "latest": None, "notes": "", "available": False,
          "state": "idle", "progress": 0, "error": None, "page": PAGE}
_checked_at = 0.0


def _parse(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": f"SamDownloader/{CURRENT}"})
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - fixed https URL


def _mac_bundle():
    """/Applications/SamDownloader.app when running from a packaged Mac app."""
    path = os.path.abspath(sys.executable)
    while path != "/" and not path.endswith(".app"):
        path = os.path.dirname(path)
    return path if path.endswith(".app") else None


def _asset():
    if sys.platform == "win32":
        return "SamDownloader-Setup-Windows.exe"
    if sys.platform == "darwin":
        return "SamDownloader-macOS-" + ("AppleSilicon" if platform.machine() == "arm64" else "Intel") + ".dmg"
    return None


def can_install():
    if not FROZEN or not _asset():
        return False
    if sys.platform == "darwin":
        bundle = _mac_bundle()
        return bool(bundle) and os.access(os.path.dirname(bundle), os.W_OK)
    return True


def status(check=True):
    """Current update state; looks at the feed when the last look is old."""
    global _checked_at
    if check and _state["state"] == "idle" and time.time() - _checked_at > CHECK_EVERY:
        _checked_at = time.time()
        try:
            import json
            with _get(FEED) as r:
                data = json.loads(r.read().decode("utf-8"))
            with _lock:
                _state["latest"] = str(data["version"])
                _state["notes"] = str(data.get("notes") or "")
                _state["available"] = _parse(_state["latest"]) > _parse(CURRENT)
        except Exception as e:  # noqa: BLE001 - offline etc.: try again next time
            _checked_at = time.time() - CHECK_EVERY + 120
            print("update check failed:", e, flush=True)
    return dict(_state, can_install=can_install())


def install():
    """Starts downloading and installing the latest version in the background."""
    with _lock:
        if not _state["available"] or not can_install() or _state["state"] in ("downloading", "installing"):
            return dict(_state, can_install=can_install())
        _state.update(state="downloading", progress=0, error=None)
    threading.Thread(target=_install, daemon=True).start()
    return dict(_state, can_install=True)


def _install():
    try:
        name = _asset()
        url = f"{BASE}/releases/download/v{_state['latest']}/{name}"
        folder = tempfile.mkdtemp(prefix="samdl-update-")
        path = os.path.join(folder, name)
        _download(url, path)
        _state.update(state="installing", progress=100)
        if sys.platform == "win32":
            _run_windows_installer(path)
        else:
            _swap_mac_app(path, folder)
        time.sleep(1.5)  # let the page show "installing" before the window closes
        _quit()
    except Exception as e:  # noqa: BLE001
        print("update failed:", e, flush=True)
        _state.update(state="error", error=f"The update couldn't be installed ({e}). "
                                            "Try again, or download it from the download page.")


def _download(url, path, attempts=6):
    """Saves url to path; a dropped or stalled connection carries on where it stopped (HTTP Range)."""
    failures = 0
    while True:
        have = os.path.getsize(path) if os.path.exists(path) else 0
        req = urllib.request.Request(url, headers={"User-Agent": f"SamDownloader/{CURRENT}"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - fixed https URL
                resumed = r.status == 206
                if resumed:
                    total = int((r.headers.get("Content-Range") or "/0").rsplit("/", 1)[1] or 0)
                else:
                    total, have = int(r.headers.get("Content-Length") or 0), 0
                done = have
                with open(path, "ab" if resumed else "wb") as f:
                    while chunk := r.read(1 << 18):
                        f.write(chunk)
                        done += len(chunk)
                        failures = 0  # making progress
                        if total:
                            _state["progress"] = round(done * 100 / total)
            if total and done != total:
                raise OSError(f"cut off at {done} of {total} bytes")
            return
        except OSError as e:  # URLError, timeouts and resets are all OSErrors
            failures += 1
            print(f"update download: {e} (attempt {failures})", flush=True)
            if failures >= attempts:
                raise
            time.sleep(3 * failures)


def _run_windows_installer(path):
    # /SILENT shows only a progress window; installer.iss reopens the app afterwards.
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                     creationflags=flags, close_fds=True)


def _swap_mac_app(dmg, folder):
    bundle = _mac_bundle()
    mount = os.path.join(folder, "mnt")
    os.makedirs(mount)
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-noverify", "-quiet", "-mountpoint", mount, dmg],
                   check=True, timeout=300)
    apps = [n for n in os.listdir(mount) if n.endswith(".app")]
    if not apps:
        raise OSError("no app in the download")
    new, b, old = shlex.quote(os.path.join(mount, apps[0])), shlex.quote(bundle), shlex.quote(bundle + ".old")
    # Runs after this app has quit: replace the bundle (put the old one back if that fails), reopen.
    script = (f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 0.5; done; "
              f"rm -rf {old}; mv {b} {old} && (ditto {new} {b} && rm -rf {old} || (rm -rf {b}; mv {old} {b})); "
              f"xattr -dr com.apple.quarantine {b} 2>/dev/null; "
              f"hdiutil detach -quiet {shlex.quote(mount)}; open {b}")
    subprocess.Popen(["/bin/sh", "-c", script], start_new_session=True, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


QUIT_HANDLER = None  # desktop.py: closes the window like "Quit" in the tray, so the app ends cleanly


def _quit():
    """Ends the app so the installer / Mac swap can replace it. The window is closed properly first:
    killing the process while the Windows window library still runs shows a "stopped working" report."""
    if QUIT_HANDLER:
        try:
            QUIT_HANDLER()
            time.sleep(10)  # the app normally ends well within this; if not, end it below
        except Exception as e:  # noqa: BLE001
            print("clean quit failed:", e, flush=True)
    try:
        atexit._run_exitfuncs()  # stops the iPhone-link connector etc.
    finally:
        os._exit(0)
