@echo off
rem Start only the wake bridge (livewatch must already be running on port 8791).
setlocal
set "runtime=%~dp0runtime\python"
if not exist "%runtime%\pythonw.exe" goto missing
start "" /d "%~dp0." "%runtime%\pythonw.exe" -B -m dsh_live_watch.wake.bridge %*
exit /b 0

:missing
echo Bundled Python is missing. Restore the runtime\python folder from the complete package.
pause
exit /b 1