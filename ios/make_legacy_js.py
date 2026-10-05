"""Makes copies of yt-dlp's YouTube solver scripts that older iPhones can run.

The solver uses JavaScript from 2021-2022 (class fields, ?., ??, ||=) that the
JavaScriptCore in iOS 13.0-14.4 can't parse. esbuild rewrites it as ES2019; the copies
are saved under the SHA3-512 hash of the original, which is how samdl_jsc.py finds them.
Run by build_ios.sh:  python3 make_legacy_js.py app_packages
"""
import hashlib
import os
import shutil
import subprocess
import sys

ESBUILD = "esbuild@0.28.2"
OUT_DIR = "samdl_legacy_js"  # inside app_packages


def downlevel(code: str) -> str:
    """Rewrites a script as ES2019 (needs Node.js; esbuild is fetched by npx)."""
    return subprocess.run(
        [shutil.which("npx") or "npx", "--yes", ESBUILD, "--log-level=warning", "--target=es2019",
         "--minify-whitespace"],
        input=code, stdout=subprocess.PIPE, text=True, encoding="utf-8", check=True,
    ).stdout


def script_hash(code: str) -> str:
    return hashlib.sha3_512(code.encode()).hexdigest()  # same as yt-dlp's Script.hash


def main(packages: str):
    sys.path.insert(0, packages)
    import yt_dlp_ejs.yt.solver as solver  # read the same way yt-dlp does

    out = os.path.join(packages, OUT_DIR)
    os.makedirs(out, exist_ok=True)
    for code in (solver.lib(), solver.core()):
        with open(os.path.join(out, script_hash(code) + ".js"), "w", encoding="utf-8") as f:
            f.write(downlevel(code))
    print(f"Made ES2019 solver scripts for older iPhones in {out}")


if __name__ == "__main__":
    main(sys.argv[1])
