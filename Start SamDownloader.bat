@echo off
title SamDownloader
cd /d "%~dp0"
echo Updating downloader engine (keeps sites working)...
python -m pip install -q -U -r requirements.txt
python app.py
pause
