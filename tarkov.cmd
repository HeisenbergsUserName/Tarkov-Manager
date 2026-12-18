@echo off
setlocal
set "PYTHONUTF8=1"
uv run --frozen --project "%~dp0projects\webui" tarkov %*
exit /b %errorlevel%
