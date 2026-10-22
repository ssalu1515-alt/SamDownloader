"""Entry point when SamDownloader runs inside the iOS app (started by python_runtime.c).

Serves the same page and API as the desktop app on 127.0.0.1; the Swift host shows it
in a WKWebView and handles iPhone-only actions (merging, Photos, sharing, pasting).
"""
import gzip
import hashlib
import json
import os
import threading

# iOS gives secondary threads small stacks; yt-dlp's parsers need more.
threading.stack_size(16 * 1024 * 1024)

import samdl_jsc  # noqa: E402,F401  - registers the JavaScriptCore YouTube solver
import app  # noqa: E402


def _add_selftest_routes():
    """CI-only checks (enabled with SAMDL_SELFTEST=1); never present in normal use."""
    from flask import jsonify, request

    @app.app.get("/api/selftest/jsc")
    def selftest_jsc():
        return jsonify(result=samdl_jsc.engine().evaluate("6 * 7"))

    @app.app.get("/api/selftest/ejs")
    def selftest_ejs():
        # Real YouTube challenges recorded on a desktop; must give identical answers here.
        with gzip.open(os.path.join(app.DOWNLOAD_DIR, "ejs_input.js.gz"), "rt", encoding="utf-8") as f:
            script = f.read()
        with open(os.path.join(app.DOWNLOAD_DIR, "ejs_expected.json"), encoding="utf-8") as f:
            expected = json.load(f)["expected"]
        out = json.loads(samdl_jsc.engine().evaluate(samdl_jsc.wrap_script(script)))
        return jsonify(match=out["responses"] == expected, responses=out["responses"])

    @app.app.get("/api/selftest/legacy")
    def selftest_legacy():
        # ES2019 copies of the current solver scripts, for iOS 13.0-14.4, must be in the app.
        import yt_dlp_ejs.yt.solver as solver
        return jsonify(ok=all(samdl_jsc.legacy_script(hashlib.sha3_512(code.encode()).hexdigest())
                              for code in (solver.lib(), solver.core())),
                       needed_here=samdl_jsc.needs_legacy_scripts())

    @app.app.get("/api/selftest/telegram")
    def selftest_telegram():
        # Telegram's AES-IGE through CommonCrypto must match Telethon's reference implementation.
        import time
        import pyaes  # noqa: F401 - Telethon's fallback, used as the reference
        import telethon.crypto.aes as ref
        import telegram_dl
        impl = telegram_dl.fast_aes()
        ref.cryptg = None
        key, iv, data = os.urandom(32), os.urandom(32), os.urandom(16 * 512)
        match = bool(impl) and (impl.decrypt_ige(data, key, iv) == ref.AES.decrypt_ige(data, key, iv)
                                and impl.encrypt_ige(data, key, iv) == ref.AES.encrypt_ige(data, key, iv))
        big = os.urandom(2 << 20)
        start = time.time()
        if impl:
            impl.decrypt_ige(big, key, iv)
        return jsonify(match=match, backend=type(impl).__name__, mb_per_s=round(2 / max(time.time() - start, 1e-6), 1),
                       link=telegram_dl.parse_link("https://t.me/c/123/45"), configured=app.TG.configured())

    @app.app.get("/api/selftest/merge")
    def selftest_merge():
        d = app.DOWNLOAD_DIR
        out = os.path.join(d, "merged.mp4")
        app.ios_merge(os.path.join(d, request.args["video"]), os.path.join(d, request.args["audio"]), out)
        return jsonify(ok=True, size=os.path.getsize(out))


def run(port):
    if os.environ.get("SAMDL_SELFTEST"):
        _add_selftest_routes()
    print(f"SamDownloader engine on http://127.0.0.1:{port}  downloads: {app.DOWNLOAD_DIR}", flush=True)
    app.app.run(host="127.0.0.1", port=port, threaded=True, use_reloader=False)
