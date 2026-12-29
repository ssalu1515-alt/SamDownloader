const $ = s => document.querySelector(s);

// Offer the visitor's own device first.
const ua = navigator.userAgent;
const os = /iPhone|iPad|iPod/.test(ua) || (/Mac/.test(ua) && navigator.maxTouchPoints > 1) ? "iphone"
  : /Android/.test(ua) ? "android" : /Windows/.test(ua) ? "windows" : /Mac/.test(ua) ? "mac" : null;
const main = { windows: ["Download for Windows", "/dl/windows"], android: ["Download for Android", "/dl/android"],
  mac: ["Download for Mac", "#downloads"], iphone: ["Use it on this iPhone", "#iphone"] }[os];
if (main) {
  $("#mainGet").textContent = main[0]; $("#mainGet").href = main[1];
  const row = $(`[data-os=${os}]`), tag = document.createElement("span");
  tag.className = "mine"; tag.textContent = "This device";
  row.querySelector("h3").append(tag);
  row.parentNode.prepend(row);
}

let db = null;
fetch("/api/site").then(r => r.json()).then(site => {
  if (site.version) $("#version").textContent = `, version ${site.version}`;
  if (site.version && site.notes) $("#notes").textContent = `New in ${site.version}: ${site.notes}`;
  db = site.supabase;
  if (db) document.querySelectorAll("[data-connected]").forEach(e => { e.hidden = false; });
}).catch(() => {});

function wire(id, fn, args, thanks) {
  const form = $(id), say = form.querySelector(".say"), button = form.querySelector("button");
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(form));
    button.disabled = true; say.textContent = ""; say.className = "say";
    try {
      if (!f.website) {  // only bots fill the hidden field
        const r = await fetch(`${db.url}/rest/v1/rpc/${fn}`, {
          method: "POST", headers: { apikey: db.key, "Content-Type": "application/json" }, body: JSON.stringify(args(f)),
        });
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).message);
      }
      form.reset(); say.textContent = thanks;
    } catch (err) {
      say.className = "say bad";
      say.textContent = err.message === "invalid email" ? "Check the email address and try again"
        : "That didn't go through. Check your connection and try again";
    }
    button.disabled = false;
  });
}
wire("#feedback", "send_feedback", f => ({ p_kind: f.kind, p_message: f.message, p_email: f.email || null }), "Sent. Thank you");
wire("#subscribe", "subscribe", f => ({ p_email: f.email }), "You're on the list");
