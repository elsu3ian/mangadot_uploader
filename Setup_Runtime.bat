@echo off
:: Run it to set everything up by hand. The launchers call it with --runtime when
:: something is missing: then it only uses the "runtime" folder and doesn't wait for a key.
setlocal enabledelayedexpansion
title MangaDot Runtime & Dependency Setup
cd /d "%~dp0"

echo ============================================================
echo   MangaDot Uploader - Runtime and Dependency Setup
echo ============================================================
echo.

set "RUNTIME_DIR=%~dp0runtime"
set "VENV_DIR=%~dp0.venv"
set "WAIT=pause"
if /i "%~1"=="--runtime" set "WAIT="

:: Check if already set up
if exist "%RUNTIME_DIR%\python.exe" (
    echo [*] Found existing standalone runtime in 'runtime\'.
    set "TARGET_PY=%RUNTIME_DIR%\python.exe"
    goto :install_deps
)

if not defined WAIT goto :download

if exist "%VENV_DIR%\Scripts\python.exe" (
    echo [*] Found existing virtual environment in '.venv\'.
    set "TARGET_PY=%VENV_DIR%\Scripts\python.exe"
    goto :install_deps
)

:: Step 1: Check if system Python 3.12+ is installed
echo [*] Checking for system Python...
set "SYS_PY="

where py >nul 2>&1
if not errorlevel 1 (
    py -3.12 -c "import sys; exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
    if not errorlevel 1 (
        set "SYS_PY=py -3.12"
    )
)

if "%SYS_PY%"=="" (
    where python >nul 2>&1
    if not errorlevel 1 (
        python -c "import sys; exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set "SYS_PY=python"
        )
    )
)

if not "%SYS_PY%"=="" (
    echo [+] System Python 3.12+ detected: %SYS_PY%
    echo [*] Creating isolated virtual environment in '.venv\'...
    %SYS_PY% -m venv "%VENV_DIR%"
    if exist "%VENV_DIR%\Scripts\python.exe" (
        set "TARGET_PY=%VENV_DIR%\Scripts\python.exe"
        goto :install_deps
    ) else (
        echo [!] Failed to create venv. Falling back to portable runtime download...
    )
)

:: The paths reach PowerShell as environment variables: written into the command, a folder
:: name with an apostrophe would end the text around it.
:: Step 2: Download portable Python embeddable package (~11 MB)
echo [*] No compatible Python found on system.
:download
echo [*] Downloading official Python 3.12 64-bit portable runtime (11 MB)...
if not exist "%RUNTIME_DIR%" mkdir "%RUNTIME_DIR%"
set "EMBED_ZIP=%TEMP%\python-3.12.8-embed-amd64.zip"
set "GET_PIP=%TEMP%\get-pip.py"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; " ^
    "Write-Host 'Downloading Python embed zip...'; " ^
    "(New-Object System.Net.WebClient).DownloadFile('https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip', $env:EMBED_ZIP); " ^
    "Write-Host 'Extracting to runtime...'; " ^
    "Expand-Archive -LiteralPath $env:EMBED_ZIP -DestinationPath $env:RUNTIME_DIR -Force; " ^
    "Remove-Item -LiteralPath $env:EMBED_ZIP -Force; " ^
    "foreach ($name in 'python.exe', 'python312.dll') { " ^
    "  $file = Join-Path $env:RUNTIME_DIR $name; $sign = Get-AuthenticodeSignature -LiteralPath $file; " ^
    "  if ($sign.Status -ne 'Valid' -or $sign.SignerCertificate.Subject -notmatch 'Python Software Foundation') { " ^
    "    Write-Host '[ERROR] The downloaded Python is not signed by the Python Software Foundation, so it is not used.'; " ^
    "    Remove-Item -LiteralPath (Join-Path $env:RUNTIME_DIR 'python.exe') -Force; break } }"

if not exist "%RUNTIME_DIR%\python.exe" (
    echo [ERROR] Failed to download or extract portable Python.
    echo Please check your internet connection or install Python manually.
    %WAIT%
    exit /b 1
)

:: Configure python312._pth to enable site-packages and app_bundle
echo [*] Configuring Python search paths...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$pth = Join-Path $env:RUNTIME_DIR 'python312._pth'; " ^
    "$lines = @('python312.zip', '.', 'Lib/site-packages', '../app_bundle', 'import site'); " ^
    "[System.IO.File]::WriteAllLines($pth, $lines);"

if not exist "%RUNTIME_DIR%\Lib\site-packages" mkdir "%RUNTIME_DIR%\Lib\site-packages"

:: Bootstrap pip
echo [*] Bootstrapping pip (~2 MB)...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; " ^
    "(New-Object System.Net.WebClient).DownloadFile('https://bootstrap.pypa.io/get-pip.py', $env:GET_PIP);"

"%RUNTIME_DIR%\python.exe" "%GET_PIP%" --no-cache-dir --no-warn-script-location
del "%GET_PIP%" >nul 2>&1

set "TARGET_PY=%RUNTIME_DIR%\python.exe"

:install_deps
echo.
echo ============================================================
echo   Installing / Upgrading Dependencies
echo ============================================================
echo [*] Target Python: %TARGET_PY%
echo [*] Upgrading pip...
"%TARGET_PY%" -m pip install --upgrade pip --no-cache-dir --no-warn-script-location

echo [*] Installing MangaDot requirements (GUI and CLI)...
"%TARGET_PY%" -m pip install -r requirements.txt -r app_bundle\requirements.txt --no-cache-dir --no-warn-script-location

if errorlevel 1 (
    echo.
    echo [ERROR] Some dependencies failed to install.
    %WAIT%
    exit /b 1
)

echo.
echo ============================================================
echo   SETUP COMPLETE!
echo.
echo   You can now launch MangaDot anytime using:
echo     - 'Start MangaDot GUI.bat' (Desktop GUI)
echo     - 'Run MangaDot Uploader.bat' (Terminal CLI)
echo ============================================================
echo.
%WAIT%
