@echo off
:: Sets PY to a Python 3.12+ that has every package the given app needs:
::     call find_python.bat gui | compressor | cli
:: It looks in "runtime", ".venv" and then at the Python of this PC. When none of
:: them has everything, all of it is installed into "runtime", without asking and
:: without changing the PC's own Python. Ends with an error if that fails too.
:: The browser for the in-app sign-in is not checked: the app downloads it when it is needed.

set "NEED=PySide6.QtWidgets PySide6.QtSvg requests websocket PIL mozjpeg_lossless_optimization"
if /i "%~1"=="compressor" set "NEED=PySide6.QtWidgets PySide6.QtSvg requests PIL mozjpeg_lossless_optimization"
if /i "%~1"=="cli" set "NEED=requests rookiepy questionary rich websocket PIL"
:: pyoxipng makes PNG pages smaller. There is none for Python 3.14 yet, and the apps work without it.
set "EXTRA=oxipng"
if /i "%~1"=="cli" set "EXTRA="
set "LOOK=import sys; from importlib.util import find_spec as f; new = sys.version_info >= (3, 14); sys.exit(sys.version_info < (3, 12) or not all(f(m) or (new and m == 'oxipng') for m in sys.argv[1:]))"

call :look %NEED% %EXTRA%
if defined PY exit /b 0

if exist "%~dp0..\Setup_Runtime.bat" (
    echo.
    echo   Something this app needs is missing on this PC.
    echo   Installing it into the "runtime" folder. This happens only once.
    echo.
    call "%~dp0..\Setup_Runtime.bat" --runtime
)
call :look %NEED% %EXTRA%
if not defined PY call :look %NEED%
if defined PY exit /b 0

echo.
echo   Python 3.12+ or some of its packages could not be installed.
echo   Check your internet connection and try again.
echo.
pause
exit /b 1

:look
set "PY="
for %%P in ("%~dp0..\runtime\python.exe" "%~dp0runtime\python.exe" "%~dp0..\.venv\Scripts\python.exe" "%~dp0.venv\Scripts\python.exe") do (
    if not defined PY if exist %%P %%P -c "%LOOK%" %* >nul 2>&1 && set PY=%%P
)
if not defined PY py -3.12 -c "%LOOK%" %* >nul 2>&1 && set "PY=py -3.12"
if not defined PY python -c "%LOOK%" %* >nul 2>&1 && set "PY=python"
exit /b 0
