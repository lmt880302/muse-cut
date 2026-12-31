@echo off
chcp 65001 >nul
cd /d %~dp0
where python >nul 2>nul || (echo 請先安裝 Python 3.10 以上 https://www.python.org/downloads/ & pause & exit /b 1)
where ffmpeg >nul 2>nul || echo 提醒 未偵測到 FFmpeg 請執行 winget install Gyan.FFmpeg 後重開
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip -q
pip install -r requirements.txt -q
python -m muse_cut
pause
