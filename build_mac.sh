#!/usr/bin/env bash
# Builds the macOS version: dist/SamDownloader.app and release/SamDownloader-macOS-<arch>.dmg
# Must run on a Mac (GitHub Actions does this - see .github/workflows/build-mac.yml).
set -euo pipefail
cd "$(dirname "$0")"

ARCH="$(uname -m)"                     # arm64 (Apple Silicon) or x86_64 (Intel)
FF_ARCH=$([ "$ARCH" = "arm64" ] && echo arm64 || echo x64)

python3 -m pip install -q -U --prefer-binary -r requirements.txt pywebview pystray pyinstaller

# ffmpeg/ffprobe (static builds), QuickJS for YouTube and cloudflared, bundled inside the app.
# Each download is a fixed version checked against its SHA-256 (tools/pinned_download.sh), so a
# changed or tampered file stops the build.
FF=https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1
QJS=https://github.com/quickjs-ng/quickjs/releases/download/v0.17.0
CF=https://github.com/cloudflare/cloudflared/releases/download/2026.9.3
if [ "$ARCH" = "arm64" ]; then
  SHA_FFMPEG=8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa
  SHA_FFPROBE=d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be
  SHA_FFLICENSE=cb48bf09a11f5fb576cddb0431c8f5ed0a60157a9ec942adffc13907cbe083f2
  SHA_QJS=8be3ddfe3397d2e692e4e1e8972ee9d032a0a580505d2f8b4ea528cf1b651c11
  CF_FILE=cloudflared-darwin-arm64.tgz SHA_CF=587c2cfb1c230fe36c7fa7727da78be459dae028cabe8c001291999350f07095
else
  SHA_FFMPEG=929b375c1182d956c51f7ac25e0b2b0411fb01f6f407aa15c9758efeb4242106
  SHA_FFPROBE=d4da574d6e2e197bd259b47d69cf262df9e312af24ad960444f6d806d3d4c186
  SHA_FFLICENSE=2e1d16c72fd74e12063776371da757322f8b77589386532f4fd8634bde7de1af
  SHA_QJS=9e5e101b4fd13cda3204222ca9f8be35412c41dcdef3745829633b7a67245412
  CF_FILE=cloudflared-darwin-amd64.tgz SHA_CF=d1155d0837487f261183b15c1eab6c4ebcad9dc49b94675f1524c3564cea3977
fi
fetch() { bash tools/pinned_download.sh "$@"; }
if [ ! -x bin/ffmpeg ] || [ ! -x bin/qjs ]; then
  mkdir -p bin
  fetch "$FF/ffmpeg-darwin-${FF_ARCH}.gz" "$SHA_FFMPEG" bin/ffmpeg.gz
  fetch "$FF/ffprobe-darwin-${FF_ARCH}.gz" "$SHA_FFPROBE" bin/ffprobe.gz
  gunzip -f bin/ffmpeg.gz bin/ffprobe.gz
  fetch "$FF/darwin-${FF_ARCH}.LICENSE" "$SHA_FFLICENSE" bin/FFMPEG-LICENSE.txt
  fetch "$QJS/qjs-darwin-${ARCH}" "$SHA_QJS" bin/qjs
  chmod +x bin/ffmpeg bin/ffprobe bin/qjs
fi
# Cloudflare's connector for the "iPhone link (anywhere)" button
if [ ! -x bin/cloudflared ]; then
  fetch "$CF/$CF_FILE" "$SHA_CF" bin/cloudflared.tgz
  tar -xzf bin/cloudflared.tgz -C bin cloudflared
  rm bin/cloudflared.tgz
  chmod +x bin/cloudflared
fi

# The Telegram API key (my.telegram.org) is built in when telegram_api.json is present.
TG_KEY=()
[ -f telegram_api.json ] && TG_KEY=(--add-data "telegram_api.json:.") || echo "telegram_api.json not found - Telegram sign-in will ask for an API key"
python3 -m PyInstaller --noconfirm --clean --windowed --name SamDownloader --icon assets/icon.icns \
  --osx-bundle-identifier com.samdownloader.app \
  --add-data "templates:templates" --add-data "assets:assets" --add-binary "bin:bin" ${TG_KEY[@]+"${TG_KEY[@]}"} \
  --collect-data yt_dlp_ejs --collect-all webview --hidden-import pystray._darwin \
  --distpath dist --workpath build desktop.py

# Disk image with an Applications shortcut, so users drag the app across.
mkdir -p release
STAGE="$(mktemp -d)"
cp -R dist/SamDownloader.app "$STAGE/"
ln -s /Applications "$STAGE/Applications"
DMG="release/SamDownloader-macOS-$([ "$ARCH" = "arm64" ] && echo AppleSilicon || echo Intel).dmg"
rm -f "$DMG"
hdiutil create -volname SamDownloader -srcfolder "$STAGE" -ov -format UDZO "$DMG"
echo "Built $DMG"
