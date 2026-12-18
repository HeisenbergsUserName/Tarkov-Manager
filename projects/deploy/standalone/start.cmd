@echo off
setlocal
pushd "%~dp0..\..\webui" || exit /b 1
uv run --frozen tarkov-webui --open-browser
set "result=%errorlevel%"
popd
exit /b %result%
