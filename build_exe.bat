@echo off
chcp 65001 >nul
cd /d %~dp0
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
pip install -r requirements.txt pyinstaller -q
pyinstaller muse_cut.spec --noconfirm
echo 完成 EXE 在 dist\MuseCut\MuseCut.exe
pause
