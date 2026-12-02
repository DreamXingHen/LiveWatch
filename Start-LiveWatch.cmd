@echo off
setlocal
set "runtime=%~dp0runtime\python"
if /i "%~1"=="--check" goto check
if not exist "%runtime%\pythonw.exe" goto missing
start "" /d "%~dp0." "%runtime%\pythonw.exe" -B "%~dp0run.pyw"
rem The DSH desktop plugin handles tasks. Use --bridge for a separate ACP worker.
if /i "%~1"=="--bridge" start "" /d "%~dp0." "%runtime%\pythonw.exe" -B -m dsh_live_watch.wake.bridge
exit /b %errorlevel%

:check
if not exist "%runtime%\python.exe" goto missing
"%runtime%\python.exe" -B -m scripts.check_portable
exit /b %errorlevel%

:missing
echo Bundled Python is missing. Restore the runtime\python folder from the complete package.
if /i not "%~1"=="--check" pause
exit /b 1
