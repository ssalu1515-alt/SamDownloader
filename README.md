# SamDownloader

*Developed by **MR SALLU***

Paste (or share) a video link and download it in HD. Works with YouTube, Instagram,
Facebook, TikTok, Snapchat, LinkedIn, X, Pinterest, Reddit, Vimeo and 1800+ more sites
(powered by yt-dlp). The Android app also saves WhatsApp statuses.

## Downloads (see Releases)

| File | For |
|---|---|
| `SamDownloader-Setup-Windows.exe` | Windows 10/11 installer |
| `SamDownloader-macOS-AppleSilicon.dmg` | Macs with M1/M2/M3/M4 chips |
| `SamDownloader-macOS-Intel.dmg` | Older Intel Macs |
| `SamDownloader-Android.apk` | Most Android phones (64-bit, 2017+) |
| `SamDownloader-Android-older-phones.apk` | Old 32-bit Android phones |
| `SamDownloader-Android-universal.apk` | Any Android device (bigger download) |
| `SamDownloader-iOS.ipa` | iPhone / iPad with iOS 13 or newer (iPhone 6s / SE 1st gen and every newer model) |

- **Android:** open the APK and allow "Install unknown apps" when asked.
- **Mac:** open the .dmg and drag SamDownloader to Applications. The app isn't notarized by
  Apple, so the first time: right-click it → **Open**, or System Settings → Privacy & Security
  → **Open Anyway**.
- **iPhone / iPad - easiest, any iPhone, nothing to install:** open the Windows (or Mac) app
  and click **🌐 iPhone link (anywhere)**. Scan the QR code with the iPhone camera, or send
  the link in a message. It opens in Safari on Wi-Fi or mobile data; tap Share →
  **Add to Home Screen** to keep it like an app. Downloads go to the Files app (Share →
  **Save Video** puts them in Photos). It works while the app is open on your computer, and the
  link changes each time the app restarts. Uses a free Cloudflare link; only people who have
  the link (it includes a private key) can use it.
- **iPhone / iPad - same Wi-Fi only:** **📱 Use on iPhone** does the same without Cloudflare.
- **iPhone / iPad - installed app (advanced):** `SamDownloader-iOS.ipa` runs on the phone itself
  (iOS 13 or newer), with the same Download / Accounts / Settings tabs as the Android app and
  *Share → SamDownloader* from other apps. Apple only allows installing it with **AltStore** or **Sideloadly** and an
  Apple ID, and it has to be refreshed every 7 days with a free Apple ID.

## Signing in

Public videos need no account. If YouTube says "confirm you're not a bot" (it does this to
connections that download a lot), or a video is private, use **Accounts → Sign in** in the
Windows app (YouTube, Instagram, Facebook, TikTok, X), or the Accounts tab on Android.
Logins are saved only on that device (Windows: `%LOCALAPPDATA%\SamDownloader\cookies.txt`).

## Project layout

- `app.py`, `templates/` – download engine + UI (shared by the Windows, Mac and iPhone versions)
- `desktop.py` – desktop app window (pywebview) and in-app sign-in
- `bin/` – ffmpeg, QuickJS and cloudflared (for the iPhone link), downloaded by the build scripts
- `android/` – Android app (Kotlin + Jetpack Compose, youtubedl-android)
- `tools/smoke_test.py` – end-to-end download test used by the Mac build

## Rebuilding

**Windows:** `powershell -ExecutionPolicy Bypass -File build_windows.ps1`
(needs Python 3.12 and Inno Setup 6/7).

**Mac:** runs on GitHub's Mac machines: Actions → *Build macOS app* → Run workflow (enter a
release tag to attach the .dmg files). On a Mac you can also run `bash build_mac.sh`.

**iPhone:** runs on GitHub's Mac machines: Actions → *Build iOS app* → Run workflow. On a Mac
with Xcode, XcodeGen and Node.js: `bash ios/build_ios.sh device`.

**Android:** in `android/`, set `JAVA_HOME` to a JDK 17 and run `gradlew.bat assembleRelease`.
APKs appear in `android/app/build/outputs/apk/release/`.

> **Back up `android/samdownloader-release.jks` and `android/keystore.properties`.**
> Updates to the Android app must be signed with this same key, or phones will refuse
> to install them over the old version. Don't share these files publicly.

## Licences

yt-dlp (Unlicense), FFmpeg (GPL build – see `bin/FFMPEG-LICENSE.txt`), QuickJS (MIT), cloudflared (Apache-2.0),
youtubedl-android (GPL-3.0). If you distribute the apps publicly, the GPL requires you
to offer the source code too.
