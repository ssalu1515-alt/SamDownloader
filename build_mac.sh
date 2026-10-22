#!/usr/bin/env bash
# Builds the macOS version: dist/SamDownloader.app and release/SamDownloader-macOS-<arch>.dmg
# Must run on a Mac (GitHub Actions does this - see .github/workflows/build-mac.yml).
set -euo pipefail
cd "$(dirname "$0")"

ARCH="$(uname -m)"                     # arm64 (Apple Silicon) or x86_64 (Intel)
FF_ARCH=$([ "$ARCH" = "arm64" ] && echo arm64 || echo x64)

python3 -m pip install -q -U -r requirements.txt pywebview pyinstaller

# ffmpeg/ffprobe (static builds) + QuickJS for YouTube, bundled inside the app.
if [ ! -x bin/ffmpeg ] || [ ! -x bin/qjs ]; then
  mkdir -p bin
  for tool in ffmpeg ffprobe; do
    curl -fsSL "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/${tool}-darwin-${FF_ARCH}.gz" | gunzip > "bin/${tool}"
  done
  curl -fsSL "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/darwin-${FF_ARCH}.LICENSE" -o bin/FFMPEG-LICENSE.txt
  curl -fsSL "https://github.com/quickjs-ng/quickjs/releases/download/v0.17.0/qjs-darwin-${ARCH}" -o bin/qjs
  chmod +x bin/ffmpeg bin/ffprobe bin/qjs
fi
# Cloudflare's connector for the "iPhone link (anywhere)" button
if [ ! -x bin/cloudflared ]; then
  curl -fsSL "https://github.com/cloudflare/cloudflared/releases/download/2026.9.3/cloudflared-darwin-$([ "$ARCH" = "arm64" ] && echo arm64 || echo amd64).tgz" \
    | tar -xz -C bin cloudflared
  chmod +x bin/cloudflared
fi

# The Telegram API key (my.telegram.org) is built in when telegram_api.json is present.
TG_KEY=()
[ -f telegram_api.json ] && TG_KEY=(--add-data "telegram_api.json:.") || echo "telegram_api.json not found - Telegram sign-in will ask for an API key"
python3 -m PyInstaller --noconfirm --clean --windowed --name SamDownloader --icon assets/icon.icns \
  --osx-bundle-identifier com.samdownloader.app \
  --add-data "templates:templates" --add-data "assets:assets" --add-binary "bin:bin" ${TG_KEY[@]+"${TG_KEY[@]}"} \
  --collect-data yt_dlp_ejs --collect-all webview \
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
