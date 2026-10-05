"""Checks the JavaScriptCore YouTube solver against challenges recorded on a desktop.

Runs on a Mac (same JavaScriptCore as iOS):  python ios/tests/test_jsc.py
"""
import gzip
import json
import os
import sys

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
