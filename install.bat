@echo off
setlocal
cd /d "%~dp0"
echo.
echo  === Job Hunter setup ===
echo.

rem Prefer Python 3.12 (the same one the Claude tray agent uses)
set PY=python
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.12 --version >nul 2>nul
    if not errorlevel 1 (set PY=py -3.12) else (set PY=py -3)
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating the Python environment...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo Could not create the venv. Install Python 3.10 or newer from python.org and try again.
        pause
        exit /b 1
    )
)

echo Installing packages...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Package install failed. Check your internet connection and run install.bat again.
    pause
    exit /b 1
)

echo Running the self test...
".venv\Scripts\python.exe" -m unittest discover -s tests -q
if errorlevel 1 (
    echo Some tests failed. Job Hunter may still work, but please check the output above.
)

echo Creating the Desktop and Startup shortcuts...
".venv\Scripts\python.exe" setup_shortcuts.py
if errorlevel 1 (
    pause
    exit /b 1
)

echo.
echo Done. Starting Job Hunter...
start "" ".venv\Scripts\pythonw.exe" "%~dp0app.pyw"
echo Open it any time with ctrl+alt+j or the Desktop icon.
echo.
pause
