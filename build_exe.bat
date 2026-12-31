@echo off
setlocal
cd /d "%~dp0"
title Muse Cut - Build EXE
where python >nul 2>nul
if errorlevel 1 (
    echo Python not found. Please install Python 3.10 or newer:
    echo https://www.python.org/downloads/
    echo During install, check "Add python.exe to PATH".
    pause
    exit /b 1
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
echo Installing dependencies and PyInstaller ...
python -m pip install --upgrade pip -q
pip install -r requirements.txt pyinstaller -q
if errorlevel 1 (
    echo Dependency install failed. Check your network and try again.
    pause
    exit /b 1
)
echo Building EXE with PyInstaller ...
pyinstaller muse_cut.spec --noconfirm
if errorlevel 1 (
    echo Build failed. See the messages above.
    pause
    exit /b 1
)
echo Done. EXE is at dist\MuseCut\MuseCut.exe
echo Keep the whole dist\MuseCut folder together.
pause
endlocal
