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


def main():
    failures = []
    qjs = os.path.join(app.BIN_DIR, "qjs" + app.EXE)
    out = subprocess.run([qjs, "-e", "print(6 * 7)"], capture_output=True, text=True, timeout=30)
    print("quickjs:", out.stdout.strip() or out.stderr.strip())
    if out.stdout.strip() != "42":
        failures.append("quickjs")

    c = app.app.test_client()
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
