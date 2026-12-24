@echo off
title MangaDot Uploader GUI
cd /d "%~dp0"
call "%~dp0app_bundle\find_python.bat" gui || exit /b 1

:: One line on purpose: cmd.exe reads this file from disk while it runs, and an
:: in-app update may replace it before the app has closed.
%PY% "app_bundle\main.py" %* & exit /b
