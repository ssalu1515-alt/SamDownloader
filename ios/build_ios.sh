#!/usr/bin/env bash
# Builds the iOS app on a Mac with Xcode (GitHub Actions does this - see .github/workflows/build-ios.yml).
#   bash ios/build_ios.sh simulator   -> ios/build/.../SamDownloader.app for the iOS Simulator
#   bash ios/build_ios.sh device      -> release/SamDownloader-iOS.ipa (unsigned; sign with Sideloadly)
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-device}"
PY_TAG="3.14-b11"           # BeeWare Python-Apple-support release
PY_VER="${PY_TAG%%-*}"
# SHA-256 of that release's iOS tarball: change both together (checked by tools/pinned_download.sh)
PY_SHA="b591f3301bd22a4f423c49c746cac9e55558b909fd14d6eb8327ccc62234ab7b"

# 1. Python for iOS (Python.xcframework)
if [ ! -d Python.xcframework ]; then
  echo "Downloading Python $PY_VER for iOS..."
  mkdir -p .python-support
  bash ../tools/pinned_download.sh \
    "https://github.com/beeware/Python-Apple-support/releases/download/${PY_TAG}/Python-${PY_VER}-iOS-support.${PY_TAG#*-}.tar.gz" \
    "$PY_SHA" .python-support/python.tar.gz
  tar -xzf .python-support/python.tar.gz -C .python-support
  rm .python-support/python.tar.gz
  mv "$(find .python-support -maxdepth 3 -type d -name Python.xcframework | head -n 1)" Python.xcframework
fi

# 2. SamDownloader's Python code (shared with the desktop apps)
cp ../app.py ../telegram_dl.py ../updater.py ../secure_store.py app/
rm -f app/telegram_api.json
if [ -f ../telegram_api.json ]; then cp ../telegram_api.json app/; else echo "telegram_api.json not found - Telegram sign-in will ask for an API key"; fi
rm -rf app/templates app/assets && cp -R ../templates app/templates
mkdir -p app/assets && cp ../assets/icon-square.png app/assets/

# 3. Pure-Python dependencies. Optional C speedups are removed (they'd be macOS binaries);
#    every package used here has a pure-Python fallback.
rm -rf app_packages
python3 -m pip install -q --target app_packages --no-deps \
  yt-dlp yt-dlp-ejs certifi flask werkzeug jinja2 markupsafe itsdangerous click blinker qrcode \
  telethon pyaes rsa pyasn1
find app_packages \( -name "*.so" -o -name "*.dylib" \) -delete
rm -rf app_packages/bin
# ES2019 copies of the YouTube solver for iOS 13.0-14.4 (needs Node.js for esbuild)
python3 make_legacy_js.py app_packages

# 4. Xcode project + build
xcodegen generate --quiet
if [ "$MODE" = "simulator" ]; then
  xcodebuild -quiet -project SamDownloader.xcodeproj -scheme SamDownloader -configuration Release \
    -sdk iphonesimulator -destination "generic/platform=iOS Simulator" -derivedDataPath build \
    ARCHS=arm64 ONLY_ACTIVE_ARCH=YES CODE_SIGN_IDENTITY="-" CODE_SIGNING_REQUIRED=NO build
  echo "Built ios/build/Build/Products/Release-iphonesimulator/SamDownloader.app"
else
  xcodebuild -quiet -project SamDownloader.xcodeproj -scheme SamDownloader -configuration Release \
    -sdk iphoneos -destination "generic/platform=iOS" -derivedDataPath build \
    CODE_SIGN_STYLE=Manual DEVELOPMENT_TEAM="" CODE_SIGN_IDENTITY="-" \
    CODE_SIGNING_REQUIRED=NO AD_HOC_CODE_SIGNING_ALLOWED=YES build
  # Every binary in the app must run on the oldest supported iOS (see project.yml)
  TOO_NEW=$(find build/Build/Products/Release-iphoneos/SamDownloader.app -type f | while read -r f; do
    xcrun vtool -show-build "$f" 2>/dev/null | awk -v f="${f#build/Build/Products/Release-iphoneos/}" \
      '$1 == "minos" && $2 + 0 > 13 { print "  needs iOS " $2 ": " f }' || true  # vtool fails on non-binaries
  done)
  if [ -n "$TOO_NEW" ]; then echo "Some files need a newer iOS than 13.0:"; echo "$TOO_NEW"; exit 1; fi
  echo "All binaries run on iOS 13.0 or newer"
  # Ad-hoc signed only: Sideloadly (or AltStore) re-signs it with the user's Apple ID.
  rm -rf Payload && mkdir Payload
  cp -R build/Build/Products/Release-iphoneos/SamDownloader.app Payload/
  mkdir -p ../release
  rm -f ../release/SamDownloader-iOS.ipa
  zip -qry ../release/SamDownloader-iOS.ipa Payload
  rm -rf Payload
  echo "Built release/SamDownloader-iOS.ipa"
fi
