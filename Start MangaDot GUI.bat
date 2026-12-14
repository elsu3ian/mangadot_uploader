@echo off
title MangaDot Uploader GUI
cd /d "%~dp0"

:: Each start line below is followed by "exit /b" in the same ( ) block on purpose.
:: cmd.exe reads this file from disk while it runs, and an in-app update may
:: replace it, so nothing after the app has closed may be read from the file.

:: 1. Check local standalone runtime
if exist "%~dp0runtime\python.exe" (
    "%~dp0runtime\python.exe" "app_bundle\main.py" %*
    exit /b
)

:: 2. Check local virtualenv
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "app_bundle\main.py" %*
    exit /b
)

:: 3. Check system Python with all GUI dependencies (Python 3.12+)
set "GUI_DEP_CHECK=import sys, PySide6, PySide6.QtWebEngineWidgets, requests, websocket, PIL, mozjpeg_lossless_optimization; sys.exit(0 if sys.version_info >= (3, 12) else 1)"
where py >nul 2>&1
if not errorlevel 1 (
    py -3.12 -c "%GUI_DEP_CHECK%" >nul 2>&1
    if not errorlevel 1 (
        py -3.12 "app_bundle\main.py" %*
        exit /b
    )
)

where python >nul 2>&1
if not errorlevel 1 (
    python -c "%GUI_DEP_CHECK%" >nul 2>&1
    if not errorlevel 1 (
        python "app_bundle\main.py" %*
        exit /b
    )
)

:: 4. Auto-setup prompt if environment is missing
echo ============================================================
echo   MangaDot Uploader GUI - First-Time Setup Required
echo ============================================================
echo.
echo   A Python environment with GUI dependencies (PySide6) was
echo   not found on this PC.
echo.
echo   Would you like to automatically provision a self-contained
echo   runtime and install all dependencies now?
echo   (Takes ~30 seconds, requires no admin rights)
echo.
set /p "DO_SETUP=Run automatic setup now? [Y/N]: "
if /i "%DO_SETUP%"=="Y" (
    call "%~dp0Setup_Runtime.bat"
    if exist "%~dp0runtime\python.exe" (
        "%~dp0runtime\python.exe" "app_bundle\main.py" %*
        exit /b
    )
    if exist "%~dp0.venv\Scripts\python.exe" (
        "%~dp0.venv\Scripts\python.exe" "app_bundle\main.py" %*
        exit /b
    )
)
