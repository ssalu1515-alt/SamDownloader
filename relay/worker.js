// SamDownloader permanent iPhone link (Cloudflare Worker).
//
// Each computer running SamDownloader gets a fixed address on this Worker:
//   https://<worker>/p/<id>?t=<key>
// The computer's online link (a free Cloudflare quick tunnel) gets a new random address every
// time it starts or reconnects; the app tells this Worker the current one (POST /register), and
// the Worker passes the phone's requests on to it. So a QR code scanned once keeps working,
// including from the iPhone Home Screen, as long as that computer is on and SamDownloader runs.
//
// The Worker never sees the phone key's meaning (the app checks it) and only forwards to
// *.trycloudflare.com addresses registered with that computer's secret.

const TARGET = /^https:\/\/[a-z0-9-]+\.trycloudflare\.com$/;
const ID = /^[A-Za-z0-9_-]{10,40}$/;
const COOKIE = "samdl_link";
const KEEP_DAYS = 120; // a computer that hasn't connected for this long is forgotten
const OFFLINE = new Set([502, 503, 504, 520, 521, 522, 523, 524, 525, 526, 527, 530]);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/register") {
      return request.method === "POST" ? register(request, env) : text(405, "POST only");
    }

    // /p/<id>/... names the computer (and remembers it in a cookie for the page's own requests);
    // everything else (/api/..., /manifest.webmanifest) goes to the computer in the cookie.
    let id = null, path = url.pathname, remember = false;
    const m = url.pathname.match(/^\/p\/([A-Za-z0-9_-]+)(\/.*)?$/);
    if (m) {
      id = m[1]; path = m[2] || "/"; remember = true;
    } else {
      id = readCookie(request.headers.get("Cookie"), COOKIE);
    }
    if (!id || !ID.test(id)) {
      return page(404, "Scan the QR code", "Open SamDownloader on the computer, click <b>iPhone link (anywhere)</b> and scan the QR code with this iPhone.");
    }
    const rec = await env.LINKS.get(id, "json");
    if (!rec) {
      return page(404, "This link isn't set up", "Open SamDownloader on the computer and turn on <b>iPhone link (anywhere)</b>, then try again.");
    }

    const headers = new Headers(request.headers);
    headers.delete("Host");
    headers.set("X-SamDL-Relay", `/p/${id}`); // so the app's Home Screen start address stays on this Worker
    let resp;
    try {
      resp = await fetch(rec.url + path + url.search, {
        method: request.method,
        headers,
        body: ["GET", "HEAD"].includes(request.method) ? null : request.body,
        redirect: "manual",
      });
    } catch {
      return offline(remember, id);
    }
    if (OFFLINE.has(resp.status) && !resp.headers.get("X-SamDownloader")) return offline(remember, id);

    const out = new Response(resp.body, resp);
    if (remember) out.headers.append("Set-Cookie", linkCookie(id));
    out.headers.set("Cache-Control", "no-store");
    return out;
  },
};

async function register(request, env) {
  let body;
  try { body = await request.json(); } catch { return json(400, { error: "bad request" }); }
  const { id, secret, url } = body || {};
  if (!ID.test(id || "") || typeof secret !== "string" || secret.length < 32 || !TARGET.test(url || "")) {
    return json(400, { error: "bad request" });
  }
  const hash = await sha256(secret);
  const rec = await env.LINKS.get(id, "json");
  if (rec && rec.hash !== hash) return json(403, { error: "this link belongs to another computer" });
  if (!rec || rec.url !== url || Date.now() - (rec.at || 0) > 86400000) {
    await env.LINKS.put(id, JSON.stringify({ hash, url, at: Date.now() }), { expirationTtl: KEEP_DAYS * 86400 });
  }
  return json(200, { ok: true });
}

function offline(remember, id) {
  const resp = page(503, "Your computer is off or offline",
    "SamDownloader runs on your computer, so it has to be <b>switched on, online, and running SamDownloader</b> " +
    "(it can stay in the tray / menu bar). This page tries again by itself every 15 seconds.",
    15);
  if (remember) resp.headers.append("Set-Cookie", linkCookie(id));
  return resp;
}

function page(status, title, message, refresh) {
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
${refresh ? `<meta http-equiv="refresh" content="${refresh}">` : ""}
<title>SamDownloader</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f1020;color:#f2f2ff;
font:16px -apple-system,system-ui,sans-serif;padding:24px;box-sizing:border-box;text-align:center}
h1{font-size:22px;margin:0 0 12px;background:linear-gradient(90deg,#7c5cff,#ff4fa3);-webkit-background-clip:text;color:transparent}
p{color:#a0a2c8;line-height:1.5;max-width:420px;margin:0 auto}</style></head>
<body><div><h1>${title}</h1><p>${message}</p></div></body></html>`;
  return new Response(html, { status, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } });
}

function linkCookie(id) {
  return `${COOKIE}=${id}; Path=/; Max-Age=31536000; Secure; HttpOnly; SameSite=Lax`;
}

function readCookie(header, name) {
  for (const part of (header || "").split(";")) {
    const [k, ...v] = part.trim().split("=");
    if (k === name) return v.join("=");
  }
  return null;
}

async function sha256(s) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

const json = (status, obj) => new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json" } });
const text = (status, s) => new Response(s, { status });
