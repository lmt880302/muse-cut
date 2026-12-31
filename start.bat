@echo off
setlocal
cd /d "%~dp0"
title Muse Cut
where python >nul 2>nul
if errorlevel 1 (
    echo Python not found. Please install Python 3.10 or newer:
    echo https://www.python.org/downloads/
    echo During install, check "Add python.exe to PATH".
    pause
    exit /b 1
)
where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo WARNING: FFmpeg not found. Install it with:
    echo   winget install Gyan.FFmpeg
    echo Then close this window and run start.bat again.
)
if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo Failed to create virtual environment.
        pause
        exit /b 1
    )
)
call ".venv\Scripts\activate.bat"
echo Installing dependencies ...
python -m pip install --upgrade pip -q
pip install -r requirements.txt -q
if errorlevel 1 (
    echo Dependency install failed. Check your network and try again.
    pause
    exit /b 1
)
echo Starting Muse Cut ...
python -m muse_cut
pause
endlocal
