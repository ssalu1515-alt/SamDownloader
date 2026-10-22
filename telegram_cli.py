"""Telegram engine for the Android app: one JSON request per line on stdin, replies on stdout.

The Android app starts it with the Python that youtubedl-android bundles (see
android/.../Telegram.kt) and keeps it running, so a sign-in can span several requests.

  -> {"id": 1, "cmd": "info", "url": "https://t.me/..."}
  <- {"id": 1, "ok": true, "result": {...}}            or {"id": 1, "ok": false, "error": "...", "action": ...}
  <- {"id": 2, "progress": [done, total]}              while a "download" runs; "abort" with the same id stops it
"""
import json
import os
import sys
import threading

import telegram_dl

_out_lock = threading.Lock()
_aborted = set()


def send(msg):
    with _out_lock:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def handle(tg, req):
    cmd, rid = req.get("cmd"), req.get("id")
    try:
        if cmd == "status":
            result = tg.status()
        elif cmd == "config":
            tg.set_creds(req.get("api_id", ""), req.get("api_hash", ""))
            result = tg.status()
        elif cmd == "qr":
            result = tg.start_qr()
        elif cmd == "phone":
            result = tg.send_code(req.get("phone", ""))
        elif cmd == "code":
            result = tg.submit_code(req.get("code", ""))
        elif cmd == "password":
            result = tg.submit_password(req.get("password", ""))
        elif cmd == "cancel":
            tg.cancel_login()
            result = tg.status()
        elif cmd == "logout":
            tg.logout()
            result = tg.status()
        elif cmd == "info":
            result = tg.info(req["url"])
            thumb = result.pop("thumbnail")
            if thumb:
                path = os.path.join(req["thumb_dir"], f"tg-{result['id']}.jpg")
                with open(path, "wb") as f:
                    f.write(thumb)
                result["thumbnail"] = path
        elif cmd == "download":
            path = tg.download(req["url"], req["key"], req["dir"],
                               on_progress=lambda done, total: send({"id": rid, "progress": [done, total]}),
                               cancelled=lambda: rid in _aborted)
            result = {"path": path}
        else:
            raise telegram_dl.TelegramError(f"Unknown command {cmd}")
        send({"id": rid, "ok": True, "result": result})
    except telegram_dl.Cancelled:
        send({"id": rid, "ok": False, "error": "Cancelled", "cancelled": True})
    except telegram_dl.TelegramError as e:
        send({"id": rid, "ok": False, "error": str(e), "action": e.action})
    except Exception as e:  # noqa: BLE001
        send({"id": rid, "ok": False, "error": telegram_dl.friendly(e)})
    finally:
        _aborted.discard(rid)


def main():
    tg = telegram_dl.Telegram(sys.argv[1], os.path.dirname(os.path.abspath(__file__)))
    send({"ready": True, "aes": type(telegram_dl.fast_aes()).__name__})
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except ValueError:
            continue
        if req.get("cmd") == "abort":
            _aborted.add(req.get("target"))
            continue
        # Each request on its own thread: a long download mustn't block "abort" or a status check.
        threading.Thread(target=handle, args=(tg, req), daemon=True).start()


if __name__ == "__main__":
    main()
