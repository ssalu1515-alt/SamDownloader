"""End-to-end check used by CI: lookup, MP4 download and MP3 conversion with the bundled tools.

Run from the repo root after bin/ is populated:  python tools/smoke_test.py
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402

# Small public test clips; the first one that answers is used.
TEST_VIDEOS = ["https://www.w3schools.com/html/mov_bbb.mp4", "https://download.samplelib.com/mp4/sample-5s.mp4"]
YOUTUBE = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


def download(client, url, quality):
    job = client.post("/api/download", json={"url": url, "quality": quality}).json["job_id"]
    for _ in range(300):
        s = client.get(f"/api/progress/{job}").json
        if s["status"] in ("done", "error"):
            return s
        time.sleep(1)
    return {"status": "timeout"}


def security_checks():
    """Other websites can't drive the app, and saved logins are encrypted (Keychain on a Mac)."""
    import secure_store
    failures = []
    c = app.app.test_client()
    no_token = c.post("/api/storage/clear", data="x", headers={"Content-Type": "text/plain"}).status_code
    rebind = c.get("/api/accounts", headers={"Host": "attacker.example:80"}).status_code
    with_token = c.post("/api/logout", json={"site": "x"}, headers={"X-SamDL-Token": app.LOCAL_TOKEN}).status_code
    print(f"security: command without token -> {no_token}, foreign Host -> {rebind}, with token -> {with_token}")
    if (no_token, rebind, with_token) != (403, 403, 200):
        failures.append("local-api-guard")
    blob = secure_store.protect(b"login secret")
    encrypted = blob.startswith(secure_store.MAGIC) and b"login secret" not in blob
    print("security: saved logins encrypted:", encrypted if secure_store.enabled() else "n/a on this platform")
    if secure_store.enabled() and not (encrypted and secure_store.unprotect(blob) == b"login secret"):
        failures.append("secure-store")
    return failures


def main():
    failures = []
    qjs = os.path.join(app.BIN_DIR, "qjs" + app.EXE)
    out = subprocess.run([qjs, "-e", "print(6 * 7)"], capture_output=True, text=True, timeout=30)
    print("quickjs:", out.stdout.strip() or out.stderr.strip())
    if out.stdout.strip() != "42":
        failures.append("quickjs")

    failures += security_checks()

    c = app.app.test_client()
    c.environ_base["HTTP_X_SAMDL_TOKEN"] = app.LOCAL_TOKEN  # the app window's secret
    for test_video in TEST_VIDEOS:
        info = c.post("/api/info", json={"url": test_video}).json
        print("info:", test_video, "->", info.get("title") or info.get("error"))
        if "error" not in info:
            break
    else:
        failures.append("info")
    for quality in ("best", "mp3"):
        s = download(c, test_video, quality)
        print(f"{quality}:", s["status"], s.get("filename") or s.get("error"))
        if s["status"] != "done":
            failures.append(quality)

    # YouTube often shows its bot check to datacenter IPs, so this one is informational.
    yt = c.post("/api/info", json={"url": YOUTUBE}).json
    print("youtube (informational):", yt.get("title") or yt.get("error"))

    if failures:
        sys.exit(f"FAILED: {', '.join(failures)}")
    print("smoke test passed")


if __name__ == "__main__":
    main()
