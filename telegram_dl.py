"""Telegram downloads through the user's own Telegram account (Telethon, MTProto).

Telegram's public web preview (what yt-dlp reads) only shows some posts: large videos,
media marked sensitive, posts of channels that turned the preview off and every private
channel or group say "Please open Telegram to view this post". Signed in to Telegram
here, any post the user can open in their Telegram app can be downloaded.

Shared by the desktop and iPhone apps (imported by app.py) and the Android app (run by
telegram_cli.py with the Python that youtubedl-android bundles).
"""
import asyncio
import base64
import ctypes
import ctypes.util
import json
import os
import re
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse

APP_VERSION = "1.2.8"

try:  # Windows/Mac/iPhone apps; Android's bundled helper has no secure_store (its storage is private)
    import secure_store as _secure
except ImportError:
    _secure = None
HOSTS = ("t.me", "telegram.me", "telegram.dog")
CHUNK = 512 * 1024   # bytes per request (Telegram's maximum)
PARALLEL = 4         # requests in flight while downloading


class TelegramError(Exception):
    """A message meant for the user; action is e.g. 'login:telegram'."""

    def __init__(self, message, action=None):
        super().__init__(message)
        self.action = action


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ links

def is_telegram(url):
    if url.startswith("tg://"):
        return True
    host = urlparse(url if "://" in url else "https://" + url).netloc.lower().split(":")[0].removeprefix("www.")
    return host in HOSTS


def parse_link(url):
    """Returns dict(chat, msg, story, comment) for a post link, or None (profiles, invite links...).

    chat is a username, or an int channel id for t.me/c/ links of private channels/groups.
    """
    u = urlparse(url if "://" in url else "https://" + url)
    q = parse_qs(u.query)
    if u.scheme == "tg":
        if not q.get("post", [""])[0].isdecimal():
            return None
        if u.netloc == "resolve" and q.get("domain"):
            chat = q["domain"][0]
        elif u.netloc == "privatepost" and q.get("channel", [""])[0].isdecimal():
            chat = int(q["channel"][0])
        else:
            return None
        return {"chat": chat, "msg": int(q["post"][0]), "story": False, "comment": None}
    parts = [p for p in u.path.split("/") if p]
    if parts and parts[0] == "s":  # t.me/s/<channel>/<post> (web preview page)
        parts = parts[1:]
    comment = int(q["comment"][0]) if q.get("comment", [""])[0].isdigit() else None
    if len(parts) >= 3 and parts[0] == "c" and parts[1].isdigit() and parts[-1].isdigit():
        return {"chat": int(parts[1]), "msg": int(parts[-1]), "story": False, "comment": comment}
    if len(parts) == 3 and parts[1] == "s" and parts[2].isdigit():
        return {"chat": parts[0], "msg": int(parts[2]), "story": True, "comment": None}
    if len(parts) in (2, 3) and re.fullmatch(r"[A-Za-z]\w{3,}", parts[0]) and parts[-1].isdigit():
        return {"chat": parts[0], "msg": int(parts[-1]), "story": False, "comment": comment}  # [/topic]/post
    return None


# ------------------------------------------------------------------ fast AES-IGE
# Telegram encrypts everything with AES-256-IGE. Telethon's pure-Python fallback manages
# ~100 KB/s, so use cryptg (desktop wheels), else OpenSSL (Android ships libcrypto), else
# Apple's CommonCrypto (iPhone) one block at a time.

class _OpenSSLIGE:
    def __init__(self, lib):
        self.lib = lib
        for fn in (lib.AES_set_encrypt_key, lib.AES_set_decrypt_key):
            fn.argtypes, fn.restype = [ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p], ctypes.c_int
        lib.AES_ige_encrypt.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t,
                                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        lib.AES_ige_encrypt.restype = None

    def _run(self, data, key, iv, enc):
        data = bytes(data)
        aes_key = ctypes.create_string_buffer(512)  # AES_KEY is 244 bytes
        (self.lib.AES_set_encrypt_key if enc else self.lib.AES_set_decrypt_key)(bytes(key), len(key) * 8, aes_key)
        out = ctypes.create_string_buffer(len(data))
        self.lib.AES_ige_encrypt(data, out, len(data), aes_key, ctypes.create_string_buffer(bytes(iv), 32), int(enc))
        return out.raw

    def encrypt_ige(self, data, key, iv):
        return self._run(data, key, iv, True)

    def decrypt_ige(self, data, key, iv):
        return self._run(data, key, iv, False)


class _BlockIGE:
    """IGE on top of any AES-ECB block function: block(key, encrypt) -> callable(16 bytes)."""

    def __init__(self, block):
        self.block = block

    def _run(self, data, key, iv, enc):
        aes = self.block(bytes(key), enc)
        # Encrypt: c = E(p ^ x) ^ y, then x = c, y = p.  Decrypt: p = D(c ^ y) ^ x, then x = c, y = p.
        x, y = int.from_bytes(iv[:16], "big"), int.from_bytes(iv[16:32], "big")
        out = bytearray(len(data))
        for i in range(0, len(data), 16):
            b = int.from_bytes(data[i:i + 16], "big")
            r = int.from_bytes(aes(((b ^ x) if enc else (b ^ y)).to_bytes(16, "big")), "big") ^ (y if enc else x)
            out[i:i + 16] = r.to_bytes(16, "big")
            if enc:
                x, y = r, b
            else:
                x, y = b, r
        return bytes(out)

    def encrypt_ige(self, data, key, iv):
        return self._run(data, key, iv, True)

    def decrypt_ige(self, data, key, iv):
        return self._run(data, key, iv, False)


def _commoncrypto_block():
    cc = ctypes.CDLL("/usr/lib/system/libcommonCrypto.dylib")
    cc.CCCryptorCreate.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_char_p,
                                   ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    cc.CCCryptorUpdate.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    cc.CCCryptorRelease.argtypes = [ctypes.c_void_p]

    def block(key, enc):
        ref = ctypes.c_void_p()
        # op 0 = encrypt / 1 = decrypt, algorithm 0 = AES, option 2 = ECB
        if cc.CCCryptorCreate(0 if enc else 1, 0, 2, key, len(key), None, ctypes.byref(ref)) != 0:
            raise RuntimeError("CommonCrypto AES failed")
        out, moved = ctypes.create_string_buffer(16), ctypes.c_size_t()
        update = cc.CCCryptorUpdate
        release = cc.CCCryptorRelease

        class Fn:
            def __call__(self, data):
                update(ref, data, 16, out, 16, ctypes.byref(moved))
                return out.raw

            def __del__(self):
                release(ref)
        return Fn()
    return block


def fast_aes():
    """An object with encrypt_ige/decrypt_ige, or None if cryptg already does the job."""
    try:
        import cryptg  # noqa: F401 - Telethon uses it by itself
        return None
    except ImportError:
        pass
    names = ["libcrypto.so.3", "libcrypto.so", ctypes.util.find_library("crypto"), "libcrypto-3-x64.dll"]
    for name in filter(None, names):
        try:
            lib = ctypes.CDLL(name)
            if hasattr(lib, "AES_ige_encrypt"):
                return _OpenSSLIGE(lib)
        except OSError:
            continue
    if sys.platform in ("ios", "darwin"):
        try:
            return _BlockIGE(_commoncrypto_block())
        except OSError:
            pass
    return None


def _install_fast_aes():
    import telethon.crypto.aes as tg_aes
    if tg_aes.cryptg is None:
        impl = fast_aes()
        if impl:
            tg_aes.cryptg = impl  # Telethon checks this module global on every call


# ------------------------------------------------------------------ engine

def _safe_name(text):
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", text or "").strip(" .")
    return re.sub(r"\s+", " ", text)[:120] or "Telegram"


class Telegram:
    """Thread-safe, blocking front end; Telethon runs on its own asyncio thread."""

    def __init__(self, data_dir, res_dir=None):
        self.data_dir = data_dir
        self.res_dir = res_dir
        self.session_file = os.path.join(data_dir, "telegram.json")
        self.loop = None
        self.client = None
        self.login = {}       # step: None | "qr" | "code" | "password"; plus qr_url, phone, hint, error
        self._qr_task = None
        self._lock = threading.Lock()

    # ---- credentials (my.telegram.org -> API development tools)
    def _creds(self):
        if os.environ.get("SAMDL_TG_API_ID") and os.environ.get("SAMDL_TG_API_HASH"):
            return int(os.environ["SAMDL_TG_API_ID"]), os.environ["SAMDL_TG_API_HASH"]
        for d in (self.data_dir, self.res_dir):
            path = d and os.path.join(d, "telegram_api.json")
            if path and os.path.isfile(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        c = json.load(f)
                    if str(c.get("api_id", "")).isdigit() and re.fullmatch(r"[0-9a-f]{32}", c.get("api_hash", "")):
                        return int(c["api_id"]), c["api_hash"]
                except (OSError, ValueError):
                    pass
        return None

    def configured(self):
        return self._creds() is not None

    def set_creds(self, api_id, api_hash):
        api_id, api_hash = str(api_id).strip(), str(api_hash).strip().lower()
        if not api_id.isdigit() or not re.fullmatch(r"[0-9a-f]{32}", api_hash):
            raise TelegramError("That doesn't look right: api_id is a number and api_hash has 32 letters/digits.")
        os.makedirs(self.data_dir, exist_ok=True)
        with open(os.path.join(self.data_dir, "telegram_api.json"), "w", encoding="utf-8") as f:
            json.dump({"api_id": int(api_id), "api_hash": api_hash}, f)
        self._reset()

    # ---- saved login (full access to the Telegram account: encrypted on Windows/Mac)
    def _saved(self):
        if _secure:
            _secure.migrate(self.session_file)
            text = _secure.read_text(self.session_file)
            try:
                return json.loads(text) if text else {}
            except ValueError:
                return {}
        try:
            with open(self.session_file, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save(self, name=None):
        data = {"session": self.client.session.save(), "name": name or self._saved().get("name", "")}
        os.makedirs(self.data_dir, exist_ok=True)
        if _secure:
            _secure.write_text(self.session_file, json.dumps(data))
            return
        tmp = self.session_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self.session_file)
        try:
            os.chmod(self.session_file, 0o600)
        except OSError:
            pass

    def signed_in(self):
        s = self._saved()
        return bool(s.get("session") and s.get("name"))

    def status(self):
        return {"configured": self.configured(), "signed_in": self.signed_in(), "name": self._saved().get("name", ""),
                **{k: self.login.get(k) for k in ("step", "qr_url", "phone", "hint", "error")}}

    # ---- asyncio plumbing
    def _run(self, coro, timeout=180):
        with self._lock:
            if self.loop is None:
                self.loop = asyncio.new_event_loop()
                threading.Thread(target=self.loop.run_forever, daemon=True, name="telegram").start()
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def _client(self):
        if self.client is None:
            creds = self._creds()
            if not creds:
                raise TelegramError("Telegram sign-in isn't set up in this copy of SamDownloader.", "login:telegram")
            from telethon import TelegramClient
            from telethon.sessions import StringSession
            _install_fast_aes()
            self.client = TelegramClient(
                StringSession(self._saved().get("session") or None), *creds,
                device_model="SamDownloader", system_version=sys.platform, app_version=APP_VERSION,
                flood_sleep_threshold=120, receive_updates=False)
        if not self.client.is_connected():
            try:
                await self.client.connect()
            except OSError as e:
                raise TelegramError("Couldn't reach Telegram. Check your internet connection.") from e
        return self.client

    def _reset(self):
        client, self.client = self.client, None
        self.login = {}
        if client is not None and self.loop is not None:
            asyncio.run_coroutine_threadsafe(client.disconnect(), self.loop)

    # ---- signing in
    def start_qr(self):
        """Log in by scanning a QR code with Telegram on another device (Settings -> Devices)."""
        return self._run(self._start_qr())

    async def _start_qr(self):
        client = await self._client()
        if self._qr_task and not self._qr_task.done():
            return self.status()
        self.login = {"step": "qr"}
        try:
            qr = await client.qr_login()
        except Exception as e:  # noqa: BLE001
            self.login = {"error": friendly(e)}
            return self.status()
        self.login["qr_url"] = qr.url

        async def wait():
            from telethon.errors import SessionPasswordNeededError
            try:
                while self.login.get("step") == "qr":
                    try:
                        await qr.wait(timeout=max(5, qr.expires.timestamp() - time.time()))
                        await self._finish()
                        return
                    except asyncio.TimeoutError:
                        await qr.recreate()
                        self.login["qr_url"] = qr.url
            except SessionPasswordNeededError:
                await self._need_password()
            except Exception as e:  # noqa: BLE001
                if self.login.get("step") == "qr":
                    self.login = {"error": friendly(e)}

        self._qr_task = asyncio.ensure_future(wait())
        return self.status()

    def send_code(self, phone):
        return self._run(self._send_code(phone))

    async def _send_code(self, phone):
        phone = re.sub(r"[^\d+]", "", phone or "")
        if len(phone) < 7:
            raise TelegramError("Enter your phone number with the country code, like +92 300 1234567.")
        client = await self._client()
        self.cancel_login()  # stops a running QR login
        try:
            sent = await client.send_code_request(phone)
        except Exception as e:  # noqa: BLE001
            raise TelegramError(friendly(e)) from e
        via = type(sent.type).__name__
        self.login = {"step": "code", "phone": phone, "hash": sent.phone_code_hash,
                      "hint": "Telegram sent the code to your Telegram app." if "App" in via
                      else "Telegram sent the code by SMS."}
        return self.status()

    def submit_code(self, code):
        return self._run(self._submit_code(code))

    async def _submit_code(self, code):
        from telethon.errors import SessionPasswordNeededError
        if self.login.get("step") != "code":
            raise TelegramError("Start again: enter your phone number first.")
        client = await self._client()
        try:
            await client.sign_in(self.login["phone"], re.sub(r"\D", "", code or ""), phone_code_hash=self.login["hash"])
        except SessionPasswordNeededError:
            return await self._need_password()
        except Exception as e:  # noqa: BLE001
            raise TelegramError(friendly(e)) from e
        await self._finish()
        return self.status()

    async def _need_password(self):
        hint = ""
        try:
            from telethon.tl.functions.account import GetPasswordRequest
            hint = (await self.client(GetPasswordRequest())).hint or ""
        except Exception:  # noqa: BLE001
            pass
        self.login = {"step": "password", "hint": f"Hint: {hint}" if hint else ""}
        return self.status()

    def submit_password(self, password):
        return self._run(self._submit_password(password))

    async def _submit_password(self, password):
        if self.login.get("step") != "password":
            raise TelegramError("Start again: the sign-in expired.")
        client = await self._client()
        try:
            await client.sign_in(password=password or "")
        except Exception as e:  # noqa: BLE001
            raise TelegramError(friendly(e)) from e
        await self._finish()
        return self.status()

    async def _finish(self):
        me = await self.client.get_me()
        name = " ".join(filter(None, (me.first_name, me.last_name))) or me.username or (me.phone and "+" + me.phone)
        self.login = {}
        self._save(name or "Telegram")

    def cancel_login(self):
        self.login = {}
        if self._qr_task and self.loop:
            self.loop.call_soon_threadsafe(self._qr_task.cancel)

    def logout(self):
        async def out():
            try:
                client = await self._client()
                if await client.is_user_authorized():
                    await client.log_out()
            except Exception:  # noqa: BLE001 - the saved login is removed either way
                pass
        try:
            if self.signed_in():
                self._run(out(), timeout=20)
        except Exception:  # noqa: BLE001
            pass
        if os.path.exists(self.session_file):
            os.remove(self.session_file)
        self._reset()

    # ---- posts
    async def _authorized_client(self):
        client = await self._client()
        if not await client.is_user_authorized():
            if os.path.exists(self.session_file):
                os.remove(self.session_file)  # logged out from another device
            raise TelegramError("Your Telegram login has ended. Sign in to Telegram again.", "login:telegram")
        return client

    async def _entity(self, client, chat):
        from telethon.errors import RPCError
        from telethon.tl.types import PeerChannel
        try:
            return await client.get_entity(PeerChannel(chat) if isinstance(chat, int) else chat)
        except (ValueError, TypeError, RPCError) as e:
            if isinstance(chat, int):  # private channel: find it among the user's chats
                async for d in client.iter_dialogs():
                    if getattr(d.entity, "id", None) == chat:
                        return d.entity
                raise TelegramError("This is a private channel or group you haven't joined. Join it in Telegram "
                                    "with the same account, then try again.") from e
            raise TelegramError("This Telegram channel or user doesn't exist (check the link).") from e

    async def _media(self, link):
        """Returns (media, entity, message-or-None)."""
        from telethon.errors import RPCError
        client = await self._authorized_client()
        entity = await self._entity(client, link["chat"])
        try:
            if link["story"]:
                from telethon.tl.functions.stories import GetStoriesByIDRequest
                res = await client(GetStoriesByIDRequest(peer=entity, id=[link["msg"]]))
                story = next((s for s in res.stories if getattr(s, "media", None)), None)
                if not story:
                    raise TelegramError("This story has expired or was deleted.")
                return story.media, entity, None
            if link["comment"]:
                from telethon.tl.functions.channels import GetFullChannelRequest
                full = await client(GetFullChannelRequest(entity))
                linked = next((c for c in full.chats if c.id == full.full_chat.linked_chat_id), None)
                if linked:
                    entity = linked
                    link = dict(link, msg=link["comment"])
            msg = await client.get_messages(entity, ids=link["msg"])
        except TelegramError:
            raise
        except RPCError as e:
            raise TelegramError(friendly(e)) from e
        if msg is None:
            raise TelegramError("This Telegram post doesn't exist or was deleted.")
        if msg.media is None or not (msg.document or msg.photo):
            raise TelegramError("This Telegram post has no video, photo or file to download.")
        return msg.media, entity, msg

    def info(self, url):
        return self._run(self._info(_link(url)))[0]

    async def _info(self, link):
        """Returns (details, media)."""
        from telethon import utils
        from telethon.tl.types import (DocumentAttributeAudio, DocumentAttributeFilename,
                                       DocumentAttributeVideo, MessageMediaPhoto)
        media, entity, msg = await self._media(link)
        chat_name = utils.get_display_name(entity) or str(link["chat"])
        text = (msg.message if msg else getattr(media, "caption", "")) or ""
        title = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:150] or f"{chat_name} {link['msg']}"
        out = {"title": title, "uploader": chat_name, "id": f"{getattr(entity, 'username', None) or entity.id}_{link['msg']}",
               "duration": None, "kind": "file", "options": [], "thumbnail": None}

        if isinstance(media, MessageMediaPhoto) or (msg and msg.photo and not msg.document):
            photo = media.photo
            big = max((s for s in photo.sizes if hasattr(s, "w")), key=lambda s: s.w * s.h, default=None)
            out.update(kind="photo", options=[{"key": "photo", "width": big and big.w, "height": big and big.h,
                                               "size": big and max(getattr(big, "sizes", None) or [getattr(big, "size", 0)]),
                                               "ext": "jpg", "label": "Photo"}])
            out["thumbnail"] = await self._thumb(photo, small=True)
            return out, media

        main = media.document
        docs = [main] + [d for d in (getattr(media, "alt_documents", None) or [])
                         if (d.mime_type or "").startswith("video/") and "mpegurl" not in d.mime_type]
        for doc in docs:
            attrs = {type(a): a for a in doc.attributes}
            v, a = attrs.get(DocumentAttributeVideo), attrs.get(DocumentAttributeAudio)
            fname = getattr(attrs.get(DocumentAttributeFilename), "file_name", "") or ""
            ext = (os.path.splitext(fname)[1].lstrip(".").lower()
                   or utils.get_extension(doc).lstrip(".") or "bin")
            if v and not out["duration"]:
                out["duration"] = v.duration
            if a and not out["duration"]:
                out["duration"] = a.duration
            kind = "video" if (v or (doc.mime_type or "").startswith("video/")) else "audio" if a else "file"
            if doc is main:
                out["kind"] = kind
                if kind == "file" and fname:
                    out["filename"] = fname
                if kind == "audio" and a and (a.title or a.performer):
                    out["title"] = " - ".join(filter(None, (a.performer, a.title)))
            out["options"].append({"key": str(doc.id), "width": v and v.w, "height": v and v.h,
                                   "size": doc.size, "ext": ext, "mime": doc.mime_type})
        # Biggest first; drop alternative copies with the same resolution.
        seen, opts = set(), []
        for o in sorted(out["options"], key=lambda o: (min(o["width"] or 0, o["height"] or 0), o["size"] or 0),
                        reverse=True):
            res = min(o["width"] or 0, o["height"] or 0)
            if res and res in seen:
                continue
            seen.add(res)
            opts.append(o)
        out["options"] = opts
        out["thumbnail"] = await self._thumb(main)
        return out, media

    async def _thumb(self, file, small=False):
        """JPEG bytes of the preview picture, or None."""
        sizes = [s for s in (getattr(file, "thumbs", None) or getattr(file, "sizes", None) or []) if hasattr(s, "w")]
        if not sizes:
            return None
        pick = min(sizes, key=lambda s: abs(s.w - 480)) if small else max(sizes, key=lambda s: s.w)
        try:
            return await self.client.download_media(file, file=bytes, thumb=pick)
        except Exception:  # noqa: BLE001
            return None

    def download(self, url, key, out_dir, on_progress=None, cancelled=None):
        """Downloads the file for option `key` (from info) into out_dir; returns its path."""
        return self._run(self._download(_link(url), key, out_dir, on_progress, cancelled), timeout=None)

    async def _download(self, link, key, out_dir, on_progress, cancelled):
        from telethon.tl.types import MessageMediaPhoto
        info, media = await self._info(link)
        opt = next((o for o in info["options"] if o["key"] == key), info["options"][0])
        if isinstance(media, MessageMediaPhoto):
            target = media.photo
        else:
            target = next((d for d in [media.document] + list(getattr(media, "alt_documents", None) or [])
                           if str(d.id) == opt["key"]), media.document)
        res = min(opt.get("width") or 0, opt.get("height") or 0)
        if info.get("filename"):
            name = _safe_name(os.path.splitext(info["filename"])[0])
        else:
            name = f"{_safe_name(info['title'])} [{info['id']}]" + (f" {res}p" if res else "")
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, f"{name}.{opt['ext']}")
        part = path + ".part"
        size = opt.get("size") or 0
        try:
            if isinstance(media, MessageMediaPhoto) or not size:
                await self.client.download_media(target, file=part,
                                                 progress_callback=self._progress(on_progress, cancelled, size))
            else:
                await self._parallel(target, part, size, on_progress, cancelled)
        except BaseException:
            if os.path.exists(part):
                os.remove(part)
            raise
        os.replace(part, path)
        self._save()
        return path

    @staticmethod
    def _progress(on_progress, cancelled, total):
        last = [0.0]

        def cb(done, size):
            if cancelled and cancelled():
                raise Cancelled()
            if on_progress and time.time() - last[0] > 0.3:
                last[0] = time.time()
                on_progress(done, size or total)
        return cb

    async def _parallel(self, doc, path, size, on_progress, cancelled):
        """PARALLEL interleaved requests: worker k fetches chunks k, k+PARALLEL, ... (much faster
        than one request at a time on long-distance connections)."""
        with open(path, "wb") as f:
            f.truncate(size)
        done = [0]
        report = self._progress(on_progress, cancelled, size)
        n = min(PARALLEL, -(-size // CHUNK))

        async def worker(k, f):
            pos = k * CHUNK
            async for chunk in self.client.iter_download(doc, offset=pos, stride=n * CHUNK, chunk_size=CHUNK,
                                                         request_size=CHUNK, file_size=size):
                f.seek(pos)
                f.write(chunk)
                pos += n * CHUNK
                done[0] += len(chunk)
                report(done[0], size)
                if pos >= size:
                    break

        with open(path, "r+b") as f:
            tasks = [asyncio.ensure_future(worker(k, f)) for k in range(n)]
            try:
                await asyncio.gather(*tasks)
            finally:
                for t in tasks:
                    t.cancel()
        if done[0] < size:
            raise TelegramError("The download stopped before the end. Try again.")
        if on_progress:
            on_progress(size, size)


NOT_A_POST = ("This Telegram link isn't a post. In Telegram, long-press the video's post, tap Copy Link, "
              "and paste that.")


def _link(url):
    link = parse_link(url)
    if not link:
        raise TelegramError(NOT_A_POST)
    return link


def friendly(e):
    """User-facing text for Telethon errors."""
    name = type(e).__name__
    seconds = getattr(e, "seconds", None)
    if seconds:
        mins = max(1, round(seconds / 60))
        return f"Telegram asks to wait {mins} minute{'s' if mins != 1 else ''} before trying again."
    return {
        "PhoneNumberInvalidError": "That phone number isn't valid. Include the country code, like +92 300 1234567.",
        "PhoneNumberBannedError": "Telegram has banned this phone number.",
        "PhoneNumberUnoccupiedError": "There's no Telegram account with this phone number.",
        "PhoneCodeInvalidError": "That code isn't right. Check the code Telegram sent and try again.",
        "PhoneCodeExpiredError": "That code has expired. Ask for a new one.",
        "PasswordHashInvalidError": "Wrong password. This is your Telegram two-step verification password.",
        "ApiIdInvalidError": "Telegram rejected the app's API ID / hash. Check them at my.telegram.org.",
        "ApiIdPublishedFloodError": "Telegram blocked this API ID. Create your own at my.telegram.org.",
        "AuthKeyUnregisteredError": "Your Telegram login has ended. Sign in to Telegram again.",
        "ChannelPrivateError": "This channel is private, or you were removed from it. Join it in Telegram first.",
        "ChannelInvalidError": "This channel or group doesn't exist, or you haven't joined it.",
        "ChatForbiddenError": "You don't have access to this group.",
        "UsernameNotOccupiedError": "This Telegram channel or user doesn't exist (check the link).",
        "UsernameInvalidError": "This Telegram channel or user doesn't exist (check the link).",
        "MessageIdInvalidError": "This Telegram post doesn't exist or was deleted.",
        "FileReferenceExpiredError": "The link to this file expired. Try again.",
        "PasswordEmptyError": "Enter your Telegram two-step verification password.",
    }.get(name) or (str(e) or name)[:300]


def thumb_data_url(data):
    return "data:image/jpeg;base64," + base64.b64encode(data).decode() if data else None
