# SamDownloader

*Developed by **MR SALLU***

Paste (or share) a video link and download it in HD. Works with YouTube, Instagram,
Facebook, TikTok, Snapchat, LinkedIn, X, Pinterest, Reddit, Vimeo and 1800+ more sites
(powered by yt-dlp). The Android app also saves WhatsApp statuses.

## Ready-made files (`release/`)

| File | For |
|---|---|
| `SamDownloader-Setup-Windows.exe` | Windows 10/11 installer |
| `SamDownloader-Android.apk` | Most Android phones (64-bit, 2017+) |
| `SamDownloader-Android-older-phones.apk` | Old 32-bit Android phones |
| `SamDownloader-Android-universal.apk` | Any Android device (bigger download) |

On Android, open the APK and allow "Install unknown apps" when asked.

## Signing in

Public videos need no account. If YouTube says "confirm you're not a bot" (it does this to
connections that download a lot), or a video is private, use **Accounts → Sign in** in the
Windows app (YouTube, Instagram, Facebook, TikTok, X), or the Accounts tab on Android.
Logins are saved only on that device (Windows: `%LOCALAPPDATA%\SamDownloader\cookies.txt`).

## Project layout

- `app.py`, `templates/` – download engine + UI (shared by browser and Windows versions)
- `desktop.py` – Windows app window (pywebview)
- `bin/` – bundled ffmpeg + QuickJS for the Windows build
- `android/` – Android app (Kotlin + Jetpack Compose, youtubedl-android)

## Rebuilding

**Windows:** `powershell -ExecutionPolicy Bypass -File build_windows.ps1`
(needs Python 3.12 and Inno Setup 6/7).

**Android:** in `android/`, set `JAVA_HOME` to a JDK 17 and run `gradlew.bat assembleRelease`.
APKs appear in `android/app/build/outputs/apk/release/`.

> **Back up `android/samdownloader-release.jks` and `android/keystore.properties`.**
> Updates to the Android app must be signed with this same key, or phones will refuse
> to install them over the old version. Don't share these files publicly.

## Licences

yt-dlp (Unlicense), FFmpeg (GPL build – see `bin/FFMPEG-LICENSE.txt`), QuickJS (MIT),
youtubedl-android (GPL-3.0). If you distribute the apps publicly, the GPL requires you
to offer the source code too.
