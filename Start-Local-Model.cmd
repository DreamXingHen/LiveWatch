@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-vlm.ps1" %*
if "%errorlevel%"=="0" exit /b 0
echo Local model failed to start. See the message above.
pause
exit /b 1
