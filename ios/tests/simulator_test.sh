#!/usr/bin/env bash
# End-to-end test of the iOS app in the iOS Simulator (run after build_ios.sh simulator).
# The simulator shares the Mac's network, so the app's engine is reachable on 127.0.0.1.
set -euo pipefail
cd "$(dirname "$0")/.."
APP=build/Build/Products/Release-iphonesimulator/SamDownloader.app
BUNDLE=com.samdownloader.ios
BASE=http://127.0.0.1:8790
TOKEN=simulator-test-token   # the engine refuses commands without the app's secret (app.py LOCAL_TOKEN)
POST=(-H "Content-Type: application/json" -H "X-SamDL-Token: $TOKEN")
OUT=../release/ios-test
mkdir -p "$OUT"

DEVICE=$(xcrun simctl list devices available -j | python3 -c '
import json, sys
devs = json.load(sys.stdin)["devices"]
print(next(d["udid"] for rt, ds in sorted(devs.items(), reverse=True) if "iOS" in rt for d in ds if d["name"].startswith("iPhone")))')
echo "Simulator: $DEVICE"
xcrun simctl boot "$DEVICE" 2>/dev/null || true
xcrun simctl bootstatus "$DEVICE" -b
xcrun simctl install "$DEVICE" "$APP"

SIMCTL_CHILD_SAMDL_SELFTEST=1 SIMCTL_CHILD_SAMDL_LOCAL_TOKEN="$TOKEN" xcrun simctl launch "$DEVICE" "$BUNDLE"
xcrun simctl spawn "$DEVICE" log stream --level debug --predicate 'process == "SamDownloader"' > "$OUT/app.log" 2>&1 &
LOGPID=$!
trap 'kill $LOGPID 2>/dev/null || true' EXIT

for i in $(seq 1 120); do
  curl -fsS "$BASE/api/accounts" >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS "$BASE/api/accounts" >/dev/null || { echo "engine did not start"; tail -n 80 "$OUT/app.log"; exit 1; }
echo "engine started after ${i}s"

echo "== Commands without the app's secret are refused"
CODE=$(curl -s -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d '{}' "$BASE/api/storage/clear")
echo "without token: HTTP $CODE"; [ "$CODE" = 403 ]

DOCS="$(xcrun simctl get_app_container "$DEVICE" "$BUNDLE" data)/Documents/SamDownloader"

echo "== JavaScriptCore inside the app"
curl -fsS "$BASE/api/selftest/jsc"; echo
cp tests/fixtures/ejs_input.js.gz tests/fixtures/ejs_expected.json "$DOCS/"
curl -fsS "$BASE/api/selftest/ejs" | tee "$OUT/ejs.json" | python3 -c 'import json,sys; r=json.load(sys.stdin); print("ejs match:", r["match"]); sys.exit(0 if r["match"] else 1)'

curl -fsS "$BASE/api/selftest/legacy" | tee "$OUT/legacy.json" | python3 -c 'import json,sys; r=json.load(sys.stdin); print("older-iPhone solver scripts present:", r["ok"]); sys.exit(0 if r["ok"] else 1)'

echo "== Telegram engine (Telethon + CommonCrypto AES-IGE)"
curl -fsS "$BASE/api/selftest/telegram" | tee "$OUT/telegram.json" | python3 -c 'import json,sys; r=json.load(sys.stdin); print("telegram:", r); sys.exit(0 if r["match"] else 1)'
curl -fsS "$BASE/api/telegram/status"; echo
curl -sS "${POST[@]}" -d '{"url":"https://t.me/durov/552"}' "$BASE/api/info" | tee "$OUT/telegram-info.json" | head -c 300; echo
grep -q 'login:telegram' "$OUT/telegram-info.json"

echo "== AVFoundation merge (H.264 video + AAC audio -> MP4)"
FF=../bin/ffmpeg
"$FF" -v error -y -f lavfi -i testsrc=size=640x360:rate=30 -t 4 -c:v libx264 -pix_fmt yuv420p -an "$DOCS/v.mp4"
"$FF" -v error -y -f lavfi -i sine=frequency=440 -t 4 -c:a aac "$DOCS/a.m4a"
curl -fsS "$BASE/api/selftest/merge?video=v.mp4&audio=a.m4a"; echo
../bin/ffprobe -v error -show_entries stream=codec_type,codec_name -of csv=p=0 "$DOCS/merged.mp4" | tee "$OUT/merged-streams.txt"
grep -q video "$OUT/merged-streams.txt" && grep -q audio "$OUT/merged-streams.txt"

echo "== Real download through the app's API"
download() {  # url quality
  JOB=$(curl -fsS "${POST[@]}" -d "{\"url\":\"$1\",\"quality\":\"$2\"}" "$BASE/api/download" | python3 -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')
  for i in $(seq 1 180); do
    S=$(curl -fsS "$BASE/api/progress/$JOB")
    echo "$S" | grep -qE '"status": ?"(done|error)"' && break
    sleep 1
  done
  echo "$S"
  echo "$S" | grep -qE '"status": ?"done"'
}
curl -fsS "${POST[@]}" -d '{"url":"https://www.w3schools.com/html/mov_bbb.mp4"}' "$BASE/api/info" | head -c 300; echo
download "https://www.w3schools.com/html/mov_bbb.mp4" best
ls -la "$DOCS"

echo "== YouTube (informational - datacenter IPs often get YouTube's bot check)"
curl -sS "${POST[@]}" -d '{"url":"https://www.youtube.com/watch?v=jNQXAC9IVRw"}' "$BASE/api/info" | head -c 400; echo
download "https://www.youtube.com/watch?v=jNQXAC9IVRw" best || echo "(YouTube download not available from this runner)"

echo "== Share extension is inside the app"
ls -d "$APP/PlugIns/ShareExtension.appex"

echo "== The new screens, and a shared link opening in the app"
relaunch() {  # SAMDL_START=<tab|url>=<value>, as a shared link or tab link would pass it
  xcrun simctl terminate "$DEVICE" "$BUNDLE" || true
  SIMCTL_CHILD_SAMDL_START="$1" SIMCTL_CHILD_SAMDL_LOCAL_TOKEN="$TOKEN" xcrun simctl launch "$DEVICE" "$BUNDLE"
  for i in $(seq 1 60); do curl -fsS "$BASE/api/accounts" >/dev/null 2>&1 && break; sleep 1; done
  sleep "$2"
}
relaunch "tab=settings" 3;  xcrun simctl io "$DEVICE" screenshot "$OUT/settings.png"
relaunch "tab=accounts" 3;  xcrun simctl io "$DEVICE" screenshot "$OUT/accounts.png"
relaunch "url=https://www.w3schools.com/html/mov_bbb.mp4" 8; xcrun simctl io "$DEVICE" screenshot "$OUT/screenshot.png"
echo "== samdownloader:// is registered (iOS asks \"Open in SamDownloader?\")"
xcrun simctl openurl "$DEVICE" "samdownloader://tab/settings"; sleep 2
xcrun simctl io "$DEVICE" screenshot "$OUT/url-scheme.png"
echo "iOS simulator test passed"
