"""Packs the Telegram engine for the Android app: telegram.zip = telegram_dl + telegram_cli +
Telethon and its pure-Python dependencies, precompiled for youtubedl-android's Python 3.12.

    python tools/bundle_telegram.py <output.zip>      (run by android/app/build.gradle.kts)
"""
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGES = ["telethon==1.45.0", "pyaes==1.6.1", "rsa==4.9.1", "pyasn1==0.6.1"]
ANDROID_PYTHON = (3, 12)  # youtubedl-android 0.18's interpreter


def main(out):
    tmp = tempfile.mkdtemp()
    try:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-deps", "--no-compile",
                        "--target", tmp, *PACKAGES], check=True)
        for name in ("telegram_dl.py", "telegram_cli.py"):
            shutil.copy(os.path.join(ROOT, name), tmp)
        with open(os.path.join(tmp, "__main__.py"), "w", encoding="utf-8") as f:
            f.write("import telegram_cli\ntelegram_cli.main()\n")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        if os.path.exists(out):
            os.remove(out)
        # Bytecode only loads in the same Python version; otherwise ship sources (slower first start).
        compiled = sys.version_info[:2] == ANDROID_PYTHON
        if not compiled:
            print(f"warning: Python {sys.version_info[0]}.{sys.version_info[1]} is not 3.12 - packing sources")
        with zipfile.PyZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, optimize=1) as z:
            for entry in sorted(os.listdir(tmp)):
                path = os.path.join(tmp, entry)
                if entry.endswith(".dist-info") or entry == "bin":
                    continue
                if not compiled:
                    for base, _, files in os.walk(path) if os.path.isdir(path) else [(tmp, [], [entry])]:
                        for name in files:
                            if name.endswith(".py"):
                                full = os.path.join(base, name)
                                z.write(full, os.path.relpath(full, tmp))
                elif entry == "__main__.py":
                    z.write(path, entry)  # zipimport runs __main__ from source
                elif os.path.isdir(path) or entry.endswith(".py"):
                    z.writepy(path)
        print(f"wrote {out} ({os.path.getsize(out) // 1024} KB)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv[1])
