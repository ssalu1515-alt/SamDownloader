"""Encrypts SamDownloader's saved logins (website cookies, Telegram session, phone-link key) on disk.

Windows: DPAPI (CryptProtectData) - only this Windows user account can decrypt the files.
Mac: AES-256-GCM with a random key kept in the login Keychain.
Elsewhere (iPhone, Android's Telegram helper, Linux) the app's private storage already protects
them and files stay as they were.

Files written before 1.2.3 are plain text; they're still read, and encrypted the next time
they're saved (see migrate()).
"""
import os
import secrets
import subprocess
import sys
import threading

MAGIC = b"SAMDL-ENC1\n"
_ENTROPY = b"SamDownloader saved logins"
_lock = threading.Lock()
_mac_key = None


# ------------------------------------------------------------------ Windows (DPAPI)
def _dpapi(data, encrypt):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    data_in, _keep1 = blob(data)
    entropy, _keep2 = blob(_ENTROPY)
    out = Blob()
    if not fn(ctypes.byref(data_in), None, ctypes.byref(entropy), None, None, 0x1, ctypes.byref(out)):  # UI_FORBIDDEN
        raise OSError(f"Windows couldn't {'encrypt' if encrypt else 'decrypt'} the saved logins "
                      f"(error {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


# ------------------------------------------------------------------ Mac (Keychain + AES-GCM)
_KC = ["-s", "SamDownloader", "-a", "saved-logins-key"]


def _keychain_key():
    global _mac_key
    if _mac_key:
        return _mac_key
    found = subprocess.run(["security", "find-generic-password", *_KC, "-w"],
                           capture_output=True, text=True, timeout=30)
    if found.returncode == 0 and len(found.stdout.strip()) == 64:
        _mac_key = bytes.fromhex(found.stdout.strip())
        return _mac_key
    key = secrets.token_bytes(32)
    subprocess.run(["security", "add-generic-password", *_KC, "-U", "-w", key.hex(),
                    "-l", "SamDownloader saved logins"],
                   check=True, capture_output=True, timeout=30)
    _mac_key = key
    return key


def _aes(data, encrypt):
    from Cryptodome.Cipher import AES  # pycryptodomex, installed with yt-dlp[default]
    key = _keychain_key()
    if encrypt:
        nonce = secrets.token_bytes(12)
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        body, tag = cipher.encrypt_and_digest(data)
        return nonce + tag + body
    nonce, tag, body = data[:12], data[12:28], data[28:]
    return AES.new(key, AES.MODE_GCM, nonce=nonce).decrypt_and_verify(body, tag)


# ------------------------------------------------------------------ public
def enabled():
    return sys.platform in ("win32", "darwin")


def protect(data: bytes) -> bytes:
    if not enabled():
        return data
    with _lock:
        if sys.platform == "win32":
            return MAGIC + _dpapi(data, True)
        try:
            return MAGIC + _aes(data, True)
        except Exception as e:  # noqa: BLE001 - Keychain locked/unavailable: keep logins working
            print(f"secure_store: Keychain unavailable, saving without encryption: {e}", flush=True)
            return data


def unprotect(blob: bytes) -> bytes:
    if not blob.startswith(MAGIC):
        return blob  # saved before 1.2.3, or on a platform without encryption
    body = blob[len(MAGIC):]
    with _lock:
        return _dpapi(body, False) if sys.platform == "win32" else _aes(body, False)


def read_text(path):
    """The file's text, or None when it doesn't exist / can't be decrypted."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    try:
        return unprotect(raw).decode("utf-8")
    except Exception as e:  # noqa: BLE001 - other user, wiped Keychain...: treat as signed out
        print(f"secure_store: can't read {os.path.basename(path)}: {e}", flush=True)
        return None


def write_text(path, text):
    """Writes atomically, encrypted where supported, readable only by this user."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = protect(text.encode("utf-8"))
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def migrate(path):
    """Encrypts a file saved in plain text by an older version."""
    if not enabled():
        return
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return
    if raw and not raw.startswith(MAGIC):
        try:
            write_text(path, raw.decode("utf-8"))
        except Exception as e:  # noqa: BLE001 - keep working with the plain file
            print(f"secure_store: couldn't encrypt {os.path.basename(path)}: {e}", flush=True)
