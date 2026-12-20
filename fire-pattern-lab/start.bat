@echo off
cd /d "%~dp0"
echo [1/2] Installing packages. The first run may take a few minutes...
python -c "import numpy, pandas, scipy" >nul 2>&1
if errorlevel 1 python -m pip install -r requirements.txt
if errorlevel 1 goto fail
echo [2/2] Starting the server. Your browser will open. Close this window to stop.
python run.py
pause
exit /b 0
:fail
echo.
echo Package install failed. Install Python 3.10 or newer from python.org
echo and check "Add Python to PATH" during setup, then run this file again.
pause
exit /b 1
