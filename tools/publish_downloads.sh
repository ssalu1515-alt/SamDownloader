#!/usr/bin/env bash
# Copies a finished release to the public downloads page, which the apps check for updates.
#
#   bash tools/publish_downloads.sh 1.2.2 "What's new, one or two sentences."
#
# Run it after the private release vX.Y.Z has all its files (Windows, Android, and the Mac + iPhone
# files that GitHub Actions attaches). It uploads them plus version.json - the file every installed
# SamDownloader reads to find out a new version is out - and marks the release "Latest".
set -euo pipefail
VERSION="${1:?version, e.g. 1.2.2}"
NOTES="${2:?release notes}"
TAG="v$VERSION"
PRIVATE=ssalu1515-alt/SamDownloader
PUBLIC=ssalu1515-alt/SamDownloader-downloads
GH="${GH:-gh}"
command -v "$GH" >/dev/null || GH="$(cygpath -u "$LOCALAPPDATA" 2>/dev/null)/Programs/gh/bin/gh.exe"

FILES=(SamDownloader-Setup-Windows.exe SamDownloader-macOS-AppleSilicon.dmg SamDownloader-macOS-Intel.dmg
       SamDownloader-Android.apk SamDownloader-Android-older-phones.apk SamDownloader-Android-universal.apk
       SamDownloader-iOS.ipa)

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
for f in "${FILES[@]}"; do
  echo "Fetching $f"
  "$GH" release download "$TAG" -R "$PRIVATE" -p "$f" -D "$WORK" --clobber
done
python -c 'import json,sys; json.dump({"version": sys.argv[1], "notes": sys.argv[2]}, open(sys.argv[3], "w"))' \
  "$VERSION" "$NOTES" "$WORK/version.json"

# Upload as a draft first so no app sees version.json before every file is there.
if ! "$GH" release view "$TAG" -R "$PUBLIC" >/dev/null 2>&1; then
  "$GH" release create "$TAG" -R "$PUBLIC" --draft --title "SamDownloader $VERSION" --notes "$NOTES"
fi
for f in "${FILES[@]}" version.json; do
  uploaded=
  for try in 1 2 3; do
    if "$GH" release upload "$TAG" -R "$PUBLIC" --clobber "$WORK/$f"; then uploaded=1; break; fi
    echo "Upload of $f failed (try $try of 3)"; sleep 5
  done
  if [ -z "$uploaded" ]; then  # never go live with a file missing; running this again carries on
    echo "Not published: $f couldn't be uploaded. Run this again when the connection is better." >&2
    exit 1
  fi
done
"$GH" release edit "$TAG" -R "$PUBLIC" --draft=false --latest
echo "Published: https://github.com/$PUBLIC/releases/tag/$TAG"
