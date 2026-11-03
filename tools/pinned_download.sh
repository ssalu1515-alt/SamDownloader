#!/usr/bin/env bash
# Downloads a file and checks it against a SHA-256 before keeping it (Mac / iOS / CI builds).
#   bash tools/pinned_download.sh <url> <sha256> <output file>
# A different file (changed release, tampering, broken download) stops the build.
set -euo pipefail
URL="$1" WANT="$2" OUT="$3"
TMP="$OUT.download"
curl -fsSL --retry 3 "$URL" -o "$TMP"
if command -v sha256sum >/dev/null; then GOT="$(sha256sum "$TMP" | cut -d' ' -f1)"
else GOT="$(shasum -a 256 "$TMP" | cut -d' ' -f1)"; fi
if [ "$GOT" != "$WANT" ]; then
  rm -f "$TMP"
  echo "SHA-256 mismatch for $URL" >&2
  echo "  expected $WANT" >&2
  echo "  got      $GOT" >&2
  exit 1
fi
mv -f "$TMP" "$OUT"
