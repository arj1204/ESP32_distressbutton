@echo off
rem Double-click to start the distress server and open its dashboard.
rem First run: creates .venv and installs the packages (needs internet once).
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" if exist ".venv\installed.ok" goto run

echo First-time setup: creating the Python environment...
where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Could not create the Python environment. Install Python 3.10 or newer from python.org
    echo and tick "Add python.exe to PATH" during installation, then run this again.
    pause
    exit /b 1
)
echo Installing packages...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 (
    echo.
    echo Installing packages failed. Check the internet connection and run this again.
    pause
    exit /b 1
)
echo ok> ".venv\installed.ok"

:run
rem After changing requirements.txt, delete .venv\installed.ok to install again.
start "" ".venv\Scripts\pythonw.exe" launcher.py
endlocal
