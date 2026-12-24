@echo off
title MangaDot Batch Uploader (CLI)
cd /d "%~dp0"
set "FINISH=echo. & echo   Finished. Press any key to close this window. & pause >nul"

:: Each start line below is followed by "exit /b" in the same ( ) block on purpose.
:: cmd.exe reads this file from disk while it runs, and an in-app update may
:: replace it, so nothing after the app has closed may be read from the file.

:: 1. Check uv
where uv >nul 2>&1
if not errorlevel 1 (
    uv run mangadot.py %*
    %FINISH%
    exit /b
)

:: 2. Otherwise a Python that has every package, or a new one in "runtime"
call "%~dp0app_bundle\find_python.bat" cli || exit /b 1
%PY% mangadot.py %* & %FINISH% & exit /b
