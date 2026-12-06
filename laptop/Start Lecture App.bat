@echo off
REM ==========================================================================
REM  Starts Lecture Notes and opens it in its own app window.
REM  (The desktop icon runs this file. You can also double-click it.)
REM
REM  - First time: installs what's needed (needs internet, a few minutes)
REM  - The "brain" runs in a small window minimized on the taskbar called
REM    "Lecture Notes - keep open". Close THAT window to stop everything.
REM ==========================================================================
title Lecture Notes
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set URL=http://localhost:5000

REM ---- Already running? Just open the window ---------------------------------
curl -s -o nul -m 2 %URL%/api/status && goto open_window

REM ---- Find Python -----------------------------------------------------------
set PY=python
%PY% --version >nul 2>&1
if errorlevel 1 set PY=py
%PY% --version >nul 2>&1
if errorlevel 1 (
    echo Python is not installed.
    echo Get it from https://www.python.org/downloads/
    echo IMPORTANT: tick "Add Python to PATH" during install.
    pause
    exit /b
)

REM ---- First run only: install libraries ------------------------------------
if not exist ".installed-v2" (
    echo Installing libraries for the first time...
    %PY% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Install failed. Check your internet and try again.
        pause
        exit /b
    )
    echo done > .installed-v2
)

REM ---- Start the brain in its own minimized window --------------------------
REM cmd /k keeps the window open if something goes wrong, so you can read the error
start "Lecture Notes - keep open" /min cmd /k %PY% app.py

REM ---- Wait until it's ready (up to 60 seconds) ------------------------------
echo Starting Lecture Notes...
for /l %%i in (1,1,60) do (
    curl -s -o nul -m 1 %URL%/api/status && goto open_window
    timeout /t 1 >nul
)
echo The app didn't start. Open the "Lecture Notes - keep open" window to see why.
pause
exit /b

REM ---- Open it like an app (own window, no browser tabs) ---------------------
:open_window
set EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe
if not exist "%EDGE%" set EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe
set CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe
if exist "%EDGE%" (
    start "" "%EDGE%" --app=%URL% --window-size=920,960
) else if exist "%CHROME%" (
    start "" "%CHROME%" --app=%URL% --window-size=920,960
) else (
    start "" %URL%
)
exit /b
