@echo off
title MangaDot Uploader
cd /d "%~dp0"
call "%~dp0find_python.bat" gui || exit /b 1

:: One line on purpose: cmd.exe reads this file from disk while it runs, and an
:: in-app update may replace it before the app has closed.
%PY% main.py %* & (if errorlevel 1 pause) & exit /b
