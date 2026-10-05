"""YouTube JS-challenge solver that runs inside the app process.

yt-dlp normally solves YouTube's signature/"n" challenges by launching a JavaScript
runtime (deno, node, QuickJS) as a separate process. iOS apps may not launch processes,
so this provider evaluates yt-dlp's own EJS solver scripts with Apple's built-in
JavaScriptCore (via its C API and ctypes). Importing this module registers it.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os

from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP
from yt_dlp.extractor.youtube.jsc.provider import (
    JsChallengeProviderError,
    register_preference,
    register_provider,
)

# The EJS script prints its result with console.log(); JavaScriptCore has no console,
# so collect what would be printed and return it as the script's final value.
_PRELUDE = (
    "var __samdl_out = [];"
    "var console = {log: function () { __samdl_out.push(Array.prototype.join.call(arguments, ' ')); },"
    " warn: function () {}, error: function () {}, info: function () {}, debug: function () {}};\n"
)
_EPILOGUE = "\n;__samdl_out.join('\\n')"


def wrap_script(script: str) -> str:
    return _PRELUDE + script + _EPILOGUE


# Older iPhones (iOS 13.0-14.4) can't parse the solver's newer syntax; build_ios.sh
# saves ES2019 copies of the scripts (see ios/make_legacy_js.py), named by the original's
# hash. They also need these two functions, added in iOS 13.4 and 15.4.
_MODERN_SYNTAX_PROBE = "class A { x = 1; static y = 2 } var o = {}; o.a ||= o.b?.c ?? new A().x"
_POLYFILLS = (
    "if (!Object.hasOwn) Object.hasOwn = function (o, k) { return Object.prototype.hasOwnProperty.call(o, k); };"
    "if (!String.prototype.replaceAll) String.prototype.replaceAll = function (s, r) {"
    " return s instanceof RegExp ? this.replace(s, r) : this.split(s).join(r); };\n"
)
_needs_legacy = None


def needs_legacy_scripts() -> bool:
    """True when this JavaScriptCore is too old to parse the solver scripts as published."""
    global _needs_legacy
    if _needs_legacy is None:
        try:
            engine().evaluate(_MODERN_SYNTAX_PROBE)
            _needs_legacy = False
        except JsChallengeProviderError:
            _needs_legacy = True
    return _needs_legacy


def legacy_script(original_hash: str) -> str | None:
    import yt_dlp_ejs

    path = os.path.join(os.path.dirname(os.path.dirname(yt_dlp_ejs.__file__)),
                        "samdl_legacy_js", original_hash + ".js")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


class JavaScriptCore:
    """Minimal binding to JavaScriptCore's C API (macOS and iOS)."""

    PATH = "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"

    def __init__(self):
        lib = ctypes.CDLL(self.PATH if ctypes.util.find_library("JavaScriptCore") is None else
                          ctypes.util.find_library("JavaScriptCore"))
        p = ctypes.c_void_p
        lib.JSGlobalContextCreate.restype = p
        lib.JSGlobalContextCreate.argtypes = [p]
        lib.JSGlobalContextRelease.argtypes = [p]
        lib.JSStringCreateWithUTF8CString.restype = p
        lib.JSStringCreateWithUTF8CString.argtypes = [ctypes.c_char_p]
        lib.JSStringRelease.argtypes = [p]
        lib.JSEvaluateScript.restype = p
        lib.JSEvaluateScript.argtypes = [p, p, p, p, ctypes.c_int, ctypes.POINTER(p)]
        lib.JSValueToStringCopy.restype = p
        lib.JSValueToStringCopy.argtypes = [p, p, ctypes.POINTER(p)]
        lib.JSStringGetMaximumUTF8CStringSize.restype = ctypes.c_size_t
        lib.JSStringGetMaximumUTF8CStringSize.argtypes = [p]
        lib.JSStringGetUTF8CString.restype = ctypes.c_size_t
        lib.JSStringGetUTF8CString.argtypes = [p, ctypes.c_char_p, ctypes.c_size_t]
        self.lib = lib

    def _to_str(self, ctx, value) -> str:
        exc = ctypes.c_void_p()
        js_str = self.lib.JSValueToStringCopy(ctx, value, ctypes.byref(exc))
        if not js_str:
            return ""
        try:
            size = self.lib.JSStringGetMaximumUTF8CStringSize(js_str)
            buf = ctypes.create_string_buffer(size)
            self.lib.JSStringGetUTF8CString(js_str, buf, size)
            return buf.value.decode("utf-8", "replace")
        finally:
            self.lib.JSStringRelease(js_str)

    def evaluate(self, script: str) -> str:
        """Runs script in a fresh context and returns its final value as a string."""
        ctx = self.lib.JSGlobalContextCreate(None)
        js_script = self.lib.JSStringCreateWithUTF8CString(script.encode("utf-8"))
        try:
            exc = ctypes.c_void_p()
            value = self.lib.JSEvaluateScript(ctx, js_script, None, None, 1, ctypes.byref(exc))
            if exc.value:
                raise JsChallengeProviderError(f"JavaScriptCore error: {self._to_str(ctx, exc)}")
            return self._to_str(ctx, value)
        finally:
            self.lib.JSStringRelease(js_script)
            self.lib.JSGlobalContextRelease(ctx)


_engine = None
_engine_error = None


def engine():
    """The in-process JS engine, or None if this platform has none."""
    global _engine, _engine_error
    if _engine is None and _engine_error is None:
        try:
            _engine = JavaScriptCore()
        except OSError as e:
            _engine_error = e
    return _engine


def use_engine(evaluate):
    """Tests: plug in another in-process engine (anything with .evaluate(script) -> str)."""
    global _engine, _engine_error
    _engine, _engine_error = evaluate, None


@register_provider
class InProcessJCP(EJSBaseJCP):
    PROVIDER_NAME = "samdl-jsc"
    JS_RUNTIME_NAME = "JavaScriptCore"
    PROVIDER_VERSION = "1.0"
    BUG_REPORT_LOCATION = "https://github.com/ssalu1515-alt/SamDownloader/issues"

    def is_available(self, /) -> bool:
        return engine() is not None and self._available

    def _construct_stdin(self, player, preprocessed, requests, /) -> str:
        stdin = super()._construct_stdin(player, preprocessed, requests)
        if engine() is None or not needs_legacy_scripts():
            return stdin
        for script in (self._lib_script, self._core_script):
            legacy = legacy_script(script.hash)
            if legacy is None:
                raise JsChallengeProviderError(
                    f"No copy of solver {script.type.value} script v{script.version} for this iOS version")
            stdin = stdin.replace(script.code, legacy, 1)
        return _POLYFILLS + stdin

    def _run_js_runtime(self, stdin: str, /) -> str:
        js = engine()
        if js is None:
            raise JsChallengeProviderError(f"No in-process JavaScript engine: {_engine_error}")
        return js.evaluate(wrap_script(stdin))


@register_preference(InProcessJCP)
def _preference(provider, requests) -> int:
    return 900  # above the subprocess runtimes, which can't run on iOS anyway
