@echo off
setlocal
if exist "%~dp0runtime\python.exe" (
    "%~dp0runtime\python.exe" -X utf8 "%~dp0render.py" %*
) else (
    python -X utf8 "%~dp0render.py" %*
)
exit /b %errorlevel%
