# Builds the Windows version: dist\SamDownloader\SamDownloader.exe + installer in release\
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# bin\ holds ffmpeg + QuickJS + cloudflared. It isn't in git (ffmpeg's DLLs are over GitHub's
# 100 MB limit), so fetch them on first build.
if (-not (Test-Path bin\ffmpeg.exe) -or -not (Test-Path bin\qjs.exe)) {
    New-Item -ItemType Directory -Force bin | Out-Null
    Write-Host "Downloading ffmpeg..."
    $zip = "$env:TEMP\ffmpeg-shared.zip"
    Invoke-WebRequest "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl-shared.zip" -OutFile $zip -UseBasicParsing
    $tmp = "$env:TEMP\ffmpeg-shared"; Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    Expand-Archive $zip $tmp -Force
    $src = Get-ChildItem $tmp -Directory | Select-Object -First 1
    Copy-Item "$($src.FullName)\bin\*" bin -Exclude ffplay.exe
    Copy-Item "$($src.FullName)\LICENSE.txt" bin\FFMPEG-LICENSE.txt -ErrorAction SilentlyContinue
    Write-Host "Downloading QuickJS..."
    Invoke-WebRequest "https://github.com/quickjs-ng/quickjs/releases/download/v0.17.0/qjs-windows-x86_64.exe" -OutFile bin\qjs.exe -UseBasicParsing
}
# Cloudflare's connector for the "iPhone link (anywhere)" button
if (-not (Test-Path bin\cloudflared.exe)) {
    Write-Host "Downloading cloudflared..."
    Invoke-WebRequest "https://github.com/cloudflare/cloudflared/releases/download/2026.9.3/cloudflared-windows-amd64.exe" -OutFile bin\cloudflared.exe -UseBasicParsing
}

python -m pip install -q -U -r requirements.txt pywebview pyinstaller
# The Telegram API key (my.telegram.org) is built in when telegram_api.json is present.
$tgKey = @(); if (Test-Path telegram_api.json) { $tgKey = @("--add-data", "telegram_api.json;.") } else { Write-Warning "telegram_api.json not found - Telegram sign-in will ask for an API key" }
python -m PyInstaller --noconfirm --clean --windowed --name SamDownloader --icon assets\icon.ico `
  --add-data "templates;templates" --add-data "assets;assets" @tgKey `
  --collect-data yt_dlp_ejs --collect-all webview `
  --distpath dist --workpath build desktop.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

# ffmpeg, QuickJS and cloudflared are copied as-is (PyInstaller would duplicate the ffmpeg DLLs).
Copy-Item -Recurse -Force bin dist\SamDownloader\_internal\bin

$iscc = @("7", "6") | ForEach-Object {
    "$env:LOCALAPPDATA\Programs\Inno Setup $_\ISCC.exe", "$env:ProgramFiles\Inno Setup $_\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup $_\ISCC.exe"
  } |
  Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) { & $iscc /Q installer.iss } else { Write-Warning "Inno Setup not found - skipped installer" }
