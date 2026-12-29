// Download links (/dl/<platform>, counted in Supabase) and the page's settings (/api/site).
const RELEASES = "https://github.com/ssalu1515-alt/SamDownloader-downloads/releases/latest/download/";
const FILES = {
  "windows": "SamDownloader-Setup-Windows.exe",
  "mac-apple": "SamDownloader-macOS-AppleSilicon.dmg",
  "mac-intel": "SamDownloader-macOS-Intel.dmg",
  "android": "SamDownloader-Android.apk",
  "android-older": "SamDownloader-Android-older-phones.apk",
  "android-universal": "SamDownloader-Android-universal.apk",
  "ios": "SamDownloader-iOS.ipa",
};

async function release() {
  try {
    const r = await fetch(RELEASES + "version.json", {
      cf: { cacheTtl: 300, cacheEverything: true }, signal: AbortSignal.timeout(5000),
    });
    if (!r.ok) return {};
    const { version, notes } = await r.json();
    return { version, notes };
  } catch { return {}; }
}

async function count(env, platform) {
  const { version } = await release();
  try {
    const r = await fetch(`${env.SUPABASE_URL}/rest/v1/rpc/count_download`, {
      method: "POST",
      headers: { apikey: env.SUPABASE_KEY, "Content-Type": "application/json" },
      body: JSON.stringify({ p_platform: platform, p_version: version || "0.0.0" }),
    });
    if (!r.ok) console.error("count_download", r.status, await r.text());
  } catch (e) { console.error("count_download", e.message); }
}

export default {
  async fetch(request, env, ctx) {
    const { pathname } = new URL(request.url);
    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response("Method not allowed", { status: 405, headers: { Allow: "GET, HEAD" } });
    }
    const connected = Boolean(env.SUPABASE_URL && env.SUPABASE_KEY);

    if (pathname.startsWith("/dl/")) {
      const platform = pathname.slice(4);
      if (!Object.hasOwn(FILES, platform)) return Response.redirect(new URL("/#downloads", request.url), 302);
      // A failed count never holds up the download.
      if (connected && request.method === "GET") ctx.waitUntil(count(env, platform));
      return new Response(null, {
        status: 302, headers: { Location: RELEASES + FILES[platform], "Cache-Control": "no-store", "X-Robots-Tag": "noindex" },
      });
    }
    if (pathname === "/api/site") {
      return Response.json({
        ...(await release()),
        supabase: connected ? { url: env.SUPABASE_URL, key: env.SUPABASE_KEY } : null,
      }, { headers: { "Cache-Control": "public, max-age=60" } });
    }
    return env.ASSETS.fetch(request);
  },
};
