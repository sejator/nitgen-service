@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1"
if %ERRORLEVEL% neq 0 (
    echo Build gagal dengan kode %ERRORLEVEL%.
    exit /b %ERRORLEVEL%
)
endlocal
