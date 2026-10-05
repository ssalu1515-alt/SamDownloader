"""Checks the JavaScriptCore YouTube solver against challenges recorded on a desktop.

Runs on a Mac (same JavaScriptCore as iOS):  python ios/tests/test_jsc.py
"""
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "app"))
import samdl_jsc  # noqa: E402

js = samdl_jsc.engine()
assert js is not None, f"JavaScriptCore not available: {samdl_jsc._engine_error}"
assert js.evaluate("6 * 7") == "42"

with gzip.open(os.path.join(HERE, "fixtures", "ejs_input.js.gz"), "rt", encoding="utf-8") as f:
    script = f.read()
with open(os.path.join(HERE, "fixtures", "ejs_expected.json"), encoding="utf-8") as f:
    expected = json.load(f)["expected"]

out = json.loads(js.evaluate(samdl_jsc.wrap_script(script)))
print("responses:", out["responses"])
assert out["responses"] == expected, f"mismatch, expected {expected}"
print("JavaScriptCore solver matches the desktop result")

# Older iPhones: the same challenges through the ES2019 copy of the scripts (made the same
# way as build_ios.sh does), with the polyfilled functions removed as on iOS 13.0.
sys.path.insert(0, os.path.join(HERE, ".."))
from make_legacy_js import downlevel  # noqa: E402

split = script.index("Object.assign(globalThis, lib);")
tail = script.rindex("console.log(JSON.stringify(jsc(")
legacy = (downlevel(script[:split]) + "\nObject.assign(globalThis, lib);\n"
          + downlevel(script[split + len("Object.assign(globalThis, lib);"):tail]) + "\n" + script[tail:])
legacy_file = os.path.join(tempfile.mkdtemp(), "legacy.js")
with open(legacy_file, "w", encoding="utf-8") as f:
    f.write(legacy)
subprocess.run([shutil.which("npx") or "npx", "--yes", "acorn@8", "--ecma2019", "--silent", legacy_file], check=True)
out = json.loads(js.evaluate(samdl_jsc.wrap_script(
    "delete Object.hasOwn; delete String.prototype.replaceAll;" + samdl_jsc._POLYFILLS + legacy)))
assert out["responses"] == expected, f"older-iPhone scripts mismatch: {out['responses']}"
print("ES2019 solver scripts for older iPhones match too")
