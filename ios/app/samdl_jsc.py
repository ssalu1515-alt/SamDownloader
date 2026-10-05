"""YouTube JS-challenge solver that runs inside the app process.

yt-dlp normally solves YouTube's signature/"n" challenges by launching a JavaScript
runtime (deno, node, QuickJS) as a separate process. iOS apps may not launch processes,
so this provider evaluates yt-dlp's own EJS solver scripts with Apple's built-in
JavaScriptCore (via its C API and ctypes). Importing this module registers it.
"""
from __future__ import annotations

import ctypes
import ctypes.util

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

    def _run_js_runtime(self, stdin: str, /) -> str:
        js = engine()
        if js is None:
            raise JsChallengeProviderError(f"No in-process JavaScript engine: {_engine_error}")
        return js.evaluate(wrap_script(stdin))


@register_preference(InProcessJCP)
def _preference(provider, requests) -> int:
    return 900  # above the subprocess runtimes, which can't run on iOS anyway
