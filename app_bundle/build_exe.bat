@echo off
rem Builds dist\MangaDot Uploader.exe (single file, no console window).
rem Uses a throwaway venv so only requirements.txt + PyInstaller are present
rem (PyInstaller refuses to build if more than one Qt binding is installed).
cd /d "%~dp0"

if not exist ".venv-build\Scripts\activate.bat" (
    py -3.12 -m venv .venv-build || goto :fail
)
call ".venv-build\Scripts\activate.bat" || goto :fail

python -m pip install --upgrade pip || goto :fail
rem PySide6 adds the sign-in browser, which the .exe can't download later.
pip install -r requirements.txt PySide6 pyinstaller || goto :fail

pyinstaller --noconfirm --clean "MangaDot Uploader.spec" || goto :fail

echo.
echo Done: dist\MangaDot Uploader.exe
pause
exit /b 0

:fail
echo.
echo Build failed - see the messages above.
pause
exit /b 1
