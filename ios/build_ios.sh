#!/usr/bin/env bash
# Builds the iOS app on a Mac with Xcode (GitHub Actions does this - see .github/workflows/build-ios.yml).
#   bash ios/build_ios.sh simulator   -> ios/build/.../SamDownloader.app for the iOS Simulator
#   bash ios/build_ios.sh device      -> release/SamDownloader-iOS.ipa (unsigned; sign with Sideloadly)
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-device}"
PY_TAG="3.14-b11"           # BeeWare Python-Apple-support release
PY_VER="${PY_TAG%%-*}"

# 1. Python for iOS (Python.xcframework)
if [ ! -d Python.xcframework ]; then
  echo "Downloading Python $PY_VER for iOS..."
  mkdir -p .python-support
  curl -fsSL "https://github.com/beeware/Python-Apple-support/releases/download/${PY_TAG}/Python-${PY_VER}-iOS-support.${PY_TAG#*-}.tar.gz" \
    | tar -xz -C .python-support
  mv "$(find .python-support -maxdepth 3 -type d -name Python.xcframework | head -n 1)" Python.xcframework
fi

# 2. SamDownloader's Python code (shared with the desktop apps)
cp ../app.py app/
rm -rf app/templates app/assets && cp -R ../templates app/templates
mkdir -p app/assets && cp ../assets/icon-square.png app/assets/

# 3. Pure-Python dependencies. Optional C speedups are removed (they'd be macOS binaries);
#    every package used here has a pure-Python fallback.
rm -rf app_packages
python3 -m pip install -q --target app_packages --no-deps \
  yt-dlp yt-dlp-ejs certifi flask werkzeug jinja2 markupsafe itsdangerous click blinker qrcode
find app_packages \( -name "*.so" -o -name "*.dylib" \) -delete
rm -rf app_packages/bin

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
  # Ad-hoc signed only: Sideloadly (or AltStore) re-signs it with the user's Apple ID.
  rm -rf Payload && mkdir Payload
  cp -R build/Build/Products/Release-iphoneos/SamDownloader.app Payload/
  mkdir -p ../release
  rm -f ../release/SamDownloader-iOS.ipa
  zip -qry ../release/SamDownloader-iOS.ipa Payload
  rm -rf Payload
  echo "Built release/SamDownloader-iOS.ipa"
fi
