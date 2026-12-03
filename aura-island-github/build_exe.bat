@echo off
cd /d "%~dp0"
if not exist "build_venv\Scripts\python.exe" (
    python -m venv build_venv
    call build_venv\Scripts\pip.exe install --upgrade pip
    call build_venv\Scripts\pip.exe install PySide6-Essentials psutil pywin32 comtypes winsdk pyinstaller
)
call build_venv\Scripts\pyinstaller.exe ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --noconsole ^
    --name AuraIsland ^
    --icon AuraIsland.ico ^
    --collect-submodules winsdk ^
    --collect-binaries winsdk ^
    --hidden-import comtypes ^
    --hidden-import win32gui ^
    --hidden-import win32process ^
    --hidden-import win32api ^
    --hidden-import win32con ^
    --exclude-module tkinter ^
    --exclude-module unittest ^
    --exclude-module PySide6.QtWebEngineCore ^
    --exclude-module PySide6.QtWebEngineWidgets ^
    --exclude-module PySide6.QtPdf ^
    --exclude-module PySide6.QtQml ^
    --exclude-module PySide6.QtQuick ^
    --exclude-module PySide6.Qt3DCore ^
    --exclude-module PySide6.QtMultimedia ^
    AuraIsland.pyw
echo.
echo Build finished: "%~dp0dist\AuraIsland.exe"
