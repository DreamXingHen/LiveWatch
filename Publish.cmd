@echo off
setlocal
cd /d "%~dp0"
if not defined LOCAL_GITHUB_ROOT set "LOCAL_GITHUB_ROOT=%~d0\Github Programming"
"runtime\python\python.exe" -B -X utf8 scripts\publish.py "%LOCAL_GITHUB_ROOT%" %*
if errorlevel 1 (
    pause
    exit /b 1
)
echo Verified.
if "%~1"=="" pause
