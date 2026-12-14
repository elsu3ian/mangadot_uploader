@echo off
title MangaDot Uploader
cd /d "%~dp0"

set "PY_EXE="
set "GUI_DEP_CHECK=import sys, PySide6, PySide6.QtWebEngineWidgets, requests, websocket, PIL, mozjpeg_lossless_optimization; sys.exit(0 if sys.version_info >= (3, 12) else 1)"

if exist "%~dp0..\runtime\python.exe" (
    set PY_EXE="%~dp0..\runtime\python.exe"
    goto :run
)
if exist "%~dp0runtime\python.exe" (
    set PY_EXE="%~dp0runtime\python.exe"
    goto :run
)
if exist "%~dp0..\.venv\Scripts\python.exe" (
    set PY_EXE="%~dp0..\.venv\Scripts\python.exe"
    goto :run
)
if exist "%~dp0.venv\Scripts\python.exe" (
    set PY_EXE="%~dp0.venv\Scripts\python.exe"
    goto :run
)

where py >nul 2>&1
if not errorlevel 1 (
    py -3.12 -c "%GUI_DEP_CHECK%" >nul 2>&1
    if not errorlevel 1 (
        set "PY_EXE=py -3.12"
        goto :run
    )
)

where python >nul 2>&1
if not errorlevel 1 (
    python -c "%GUI_DEP_CHECK%" >nul 2>&1
    if not errorlevel 1 (
        set "PY_EXE=python"
        goto :run
    )
)

if exist "%~dp0..\Setup_Runtime.bat" (
    echo ============================================================
    echo   MangaDot Uploader GUI - First-Time Setup Required
    echo ============================================================
    echo.
    echo   A Python 3.12+ environment with GUI dependencies was not found.
    echo.
    set /p "DO_SETUP=Run automatic setup now? [Y/N]: "
    if /i "%DO_SETUP%"=="Y" (
        call "%~dp0..\Setup_Runtime.bat"
        if exist "%~dp0..\runtime\python.exe" (
            set PY_EXE="%~dp0..\runtime\python.exe"
            goto :run
        )
        if exist "%~dp0..\.venv\Scripts\python.exe" (
            set PY_EXE="%~dp0..\.venv\Scripts\python.exe"
            goto :run
        )
    )
)

echo ============================================================
echo   ERROR: Python 3.12+ with GUI dependencies was not found.
echo ============================================================
pause
exit /b 1

:run
:: One line on purpose: cmd.exe reads this file from disk while it runs, and an
:: in-app update may replace it before the app has closed.
%PY_EXE% main.py %* & (if errorlevel 1 pause) & exit /b
