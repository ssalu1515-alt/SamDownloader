const $ = s => document.querySelector(s);
const say = (text, bad) => { $("#say").textContent = text; $("#say").className = bad ? "say bad" : "say"; };
let sb, mode = "in", user = null;

const plain = e => ({
  invalid_credentials: "That email and password don't match",
  email_not_confirmed: "Open the link in our email first, then sign in",
  weak_password: "Choose a longer or less common password",
  same_password: "That's already your password",
  over_email_send_rate_limit: "Too many emails were sent. Wait an hour and try again",
  over_request_rate_limit: "Too many tries. Wait a few minutes",
}[e.code] || "That didn't work. Check your connection and try again");

function setMode(next) {
  mode = next; say("");
  $("#nameRow").hidden = mode !== "up";
  $("#passRow").hidden = mode === "reset";
  const pass = $("#passRow input");
  pass.required = mode !== "reset"; pass.autocomplete = mode === "up" ? "new-password" : "current-password";
  $("#enterBtn").textContent = { in: "Sign in", up: "Create account", reset: "Email me a reset link" }[mode];
  $("#title").textContent = { in: "Your account", up: "Create an account", reset: "Reset your password" }[mode];
  document.querySelectorAll("[data-mode]").forEach(b => { b.hidden = b.dataset.mode === mode; });
}

async function show(session) {
  user = session?.user || null;
  $("#signedOut").hidden = !!user; $("#signedIn").hidden = !user;
  if (!user) return;
  $("#title").textContent = "Your account"; $("#email").textContent = user.email;
  const { data, error } = await sb.from("profiles").select("display_name, wants_updates").eq("id", user.id).maybeSingle();
  if (error) return say("Your details couldn't be loaded. Refresh the page to try again", true);
  $("#profile").display_name.value = data?.display_name || "";
  $("#profile").wants_updates.checked = !!data?.wants_updates;
}

function onSubmit(id, work) {
  $(id).addEventListener("submit", async e => {
    e.preventDefault();
    const button = e.target.querySelector("button"); button.disabled = true; say("");
    try { await work(e.target); } catch (err) { say(plain(err), true); }
    button.disabled = false;
  });
}
const ok = ({ data, error }) => { if (error) throw error; return data; };

async function start() {
  let db;
  try { db = (await (await fetch("/api/site")).json()).supabase; } catch { return say("The page couldn't load. Refresh to try again", true); }
  if (!db) { $("#intro").textContent = "Accounts aren't open yet. You don't need one to use SamDownloader."; return; }
  sb = supabase.createClient(db.url, db.key);
  const here = location.origin + "/account";

  document.querySelectorAll("[data-mode]").forEach(b => b.addEventListener("click", () => setMode(b.dataset.mode)));
  onSubmit("#enter", async f => {
    const email = f.email.value.trim(), password = f.password.value;
    if (mode === "in") return ok(await sb.auth.signInWithPassword({ email, password }));
    if (mode === "reset") {
      ok(await sb.auth.resetPasswordForEmail(email, { redirectTo: here }));
      return say("If that address has an account, a reset link is on its way");
    }
    const { session } = ok(await sb.auth.signUp({ email, password, options: { emailRedirectTo: here, data: { display_name: f.elements.name.value.trim() } } }));
    if (!session) say("Check your email and open the link to finish");
  });
  onSubmit("#profile", async f => {
    ok(await sb.from("profiles").update({ display_name: f.display_name.value.trim(), wants_updates: f.wants_updates.checked }).eq("id", user.id));
    say("Saved");
  });
  onSubmit("#password", async f => { ok(await sb.auth.updateUser({ password: f.password.value })); f.reset(); say("Password changed"); });
  onSubmit("#remove", async f => {
    ok(await sb.rpc("delete_my_account")); f.reset();
    await sb.auth.signOut({ scope: "local" }); say("Your account is deleted");
  });
  $("#signOut").addEventListener("click", () => sb.auth.signOut({ scope: "local" }));
  sb.auth.onAuthStateChange((event, session) => {
    // Supabase asks not to call it again from inside this callback.
    setTimeout(() => { show(session); if (event === "PASSWORD_RECOVERY") say("Choose a new password below"); }, 0);
  });
}
start();
