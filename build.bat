@echo off
REM Step 1: build the .exe   Step 2: build Setup installer with Inno Setup
pip install -r requirements.txt
pyinstaller --noconfirm --onefile --windowed --name AnyVideoDownload --collect-all yt_dlp any_video_download.py
echo.
echo EXE ready in dist\AnyVideoDownload.exe
echo Now open installer.iss in Inno Setup (jrsoftware.org/isinfo.php) and press Compile.
pause
