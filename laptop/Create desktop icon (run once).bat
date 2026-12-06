@echo off
REM ==========================================================================
REM  Puts a "Lecture Notes" icon on your Desktop and in the Start menu.
REM  Double-click this once. After that, just use the icon.
REM ==========================================================================
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0make_shortcut.ps1"
echo.
echo Done! Look for the red "Lecture Notes" icon on your Desktop.
echo Tip: right-click it and choose "Pin to taskbar"
echo      (on Windows 11: right-click, "Show more options", "Pin to taskbar").
echo.
echo NOTE: if you move this folder later, run this file again.
pause
