@echo off
title MangaDot Image Compressor
:: Opens only the image compressor. Files and folders can be dropped on this file.
call "%~dp0app_bundle\find_python.bat" compressor || exit /b 1

:: One line on purpose: cmd.exe reads this file from disk while it runs, and an
:: in-app update may replace it before the app has closed.
%PY% "%~dp0app_bundle\compressor_app.py" %* & (if errorlevel 1 pause) & exit /b
