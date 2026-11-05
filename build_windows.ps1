# Builds the Windows version: dist\SamDownloader\SamDownloader.exe + installer in release\
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# bin\ holds ffmpeg + QuickJS + cloudflared. It isn't in git (ffmpeg's DLLs are over GitHub's
# 100 MB limit), so it's fetched here. Every download is a fixed version checked against its
# SHA-256, so a changed or tampered file stops the build instead of going into the app.
# To update one: change its URL, then put the new file's SHA-256 here (GitHub shows it on the
# release page, or: (Get-FileHash file).Hash).
$Pins = @{
    ffmpeg      = @{ Url = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/autobuild-2026-10-31-18-18/ffmpeg-N-128251-g6d1bfd7609-win64-gpl-shared.zip"
                     Sha = "de0839788c3f9a649dfb49f6f800a58532c5055ad9af7a75c0aa02043b880591" }
    qjs         = @{ Url = "https://github.com/quickjs-ng/quickjs/releases/download/v0.17.0/qjs-windows-x86_64.exe"
                     Sha = "2aeabf0092c3262d6b2609824418f7dd7ed1f1df939f73b2b15645230cac0d77" }
    cloudflared = @{ Url = "https://github.com/cloudflare/cloudflared/releases/download/2026.9.3/cloudflared-windows-amd64.exe"
                     Sha = "f096265ec2fcbe9bb6e2d64268db167ced3fcbb83d894bdb9e2fcdb26f2ea7e2" }
}

function Get-Pinned($pin, $out) {
    $tmp = "$out.download"
    Invoke-WebRequest $pin.Url -OutFile $tmp -UseBasicParsing
    $hash = (Get-FileHash $tmp -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $pin.Sha) {
        Remove-Item -Force $tmp
        throw "SHA-256 mismatch for $($pin.Url)`n  expected $($pin.Sha)`n  got      $hash"
    }
    Move-Item -Force $tmp $out
}

# bin\PINS.txt records which pinned files bin\ holds; anything else is fetched again.
$pinStamp = ($Pins.Keys | Sort-Object | ForEach-Object { $Pins[$_].Sha }) -join "`n"
$stampFile = "bin\PINS.txt"
if (-not (Test-Path $stampFile) -or (Get-Content -Raw $stampFile).Trim() -ne $pinStamp) {
    Remove-Item -Recurse -Force bin -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force bin | Out-Null
    Write-Host "Downloading ffmpeg..."
    $zip = "$env:TEMP\ffmpeg-shared.zip"
    Get-Pinned $Pins.ffmpeg $zip
    $tmp = "$env:TEMP\ffmpeg-shared"; Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    Expand-Archive $zip $tmp -Force
    $src = Get-ChildItem $tmp -Directory | Select-Object -First 1
    Copy-Item "$($src.FullName)\bin\*" bin -Exclude ffplay.exe
    Copy-Item "$($src.FullName)\LICENSE.txt" bin\FFMPEG-LICENSE.txt -ErrorAction SilentlyContinue
    Write-Host "Downloading QuickJS..."
    Get-Pinned $Pins.qjs bin\qjs.exe
    # Cloudflare's connector for the "iPhone link (anywhere)" button
    Write-Host "Downloading cloudflared..."
    Get-Pinned $Pins.cloudflared bin\cloudflared.exe
    Set-Content -Encoding ascii $stampFile $pinStamp
}

# pip and PyInstaller print notices on stderr; with "Stop" PowerShell 5.1 would treat those as
# failures, so native tools run with "Continue" and are judged by their exit code instead.
$ErrorActionPreference = "Continue"

python -m pip install -q -U --prefer-binary -r requirements.txt pywebview pystray pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
# The Telegram API key (my.telegram.org) is built in when telegram_api.json is present.
$tgKey = @(); if (Test-Path telegram_api.json) { $tgKey = @("--add-data", "telegram_api.json;.") } else { Write-Warning "telegram_api.json not found - Telegram sign-in will ask for an API key" }
python -m PyInstaller --noconfirm --clean --windowed --name SamDownloader --icon assets\icon.ico `
  --add-data "templates;templates" --add-data "assets;assets" @tgKey `
  --collect-data yt_dlp_ejs --collect-all webview --hidden-import pystray._win32 `
  --distpath dist --workpath build desktop.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

# ffmpeg, QuickJS and cloudflared are copied as-is (PyInstaller would duplicate the ffmpeg DLLs).
Copy-Item -Recurse -Force bin dist\SamDownloader\_internal\bin

$iscc = @("7", "6") | ForEach-Object {
    "$env:LOCALAPPDATA\Programs\Inno Setup $_\ISCC.exe", "$env:ProgramFiles\Inno Setup $_\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup $_\ISCC.exe"
  } |
  Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) { & $iscc /Q installer.iss } else { Write-Warning "Inno Setup not found - skipped installer" }
