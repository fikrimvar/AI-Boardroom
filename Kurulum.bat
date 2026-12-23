@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\install.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [HATA] Kurulum basarisiz oldu (kod: %RC%). Yukaridaki mesaji kontrol edin.
    if /i not "%~1"=="-NonInteractive" if /i not "%~1"=="--non-interactive" pause
    exit /b %RC%
)
exit /b 0
