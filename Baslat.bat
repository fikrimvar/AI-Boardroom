@echo off
setlocal
cd /d "%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Projeye ait .venv bulunamadi. README kurulum adimlarini uygulayin.
    pause
    exit /b 1
)
if /i "%~1"=="--kisayol" (
    powershell.exe -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "%~dp0tools\create_windows_shortcut.ps1"
    if errorlevel 1 exit /b 1
    exit /b 0
)
set "USE_CONSOLE=0"
for %%A in (%*) do (
    if /i "%%~A"=="--no-open" set "USE_CONSOLE=1"
    if /i "%%~A"=="--console" set "USE_CONSOLE=1"
)
if "%USE_CONSOLE%"=="0" if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" -E -X utf8 -m ai_boardroom %*
    exit /b 0
)
"%~dp0.venv\Scripts\python.exe" -E -X utf8 -m ai_boardroom %*
if errorlevel 1 (
    echo Uygulama hata ile kapandi. Yukaridaki hata mesajini kontrol edin.
    pause
    exit /b 1
)
