@echo off
setlocal
echo Starting Tarkov Optimizer WebUI in the default browser...
echo Use the shutdown button in WebUI to close this tab and console.
call "%~dp0projects\deploy\standalone\start.cmd"
if "%errorlevel%"=="0" exit /b 0

echo WebUI failed to start or stopped unexpectedly. See the error above.
pause
exit /b 1
