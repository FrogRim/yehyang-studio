@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Publish-GitHub.ps1" %*
set "publish_exit=%ERRORLEVEL%"
echo.
if not "%publish_exit%"=="0" echo Publication stopped. Read the error above and the .work\publication log.
pause
exit /b %publish_exit%
