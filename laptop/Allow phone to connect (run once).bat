@echo off
REM ==========================================================================
REM  Lets your phone connect to the Lecture app through Windows Firewall.
REM  Double-click it once and click "Yes" when Windows asks for permission.
REM ==========================================================================

REM ---- Ask for administrator rights (Windows shows a Yes/No box) ----------
net session >nul 2>&1
if errorlevel 1 (
    echo Asking for administrator permission...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo.
echo 1/3  Removing old rules that BLOCK Python (if any)...
powershell -NoProfile -Command "Get-NetFirewallRule -Direction Inbound -Action Block -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*python*' } | ForEach-Object { Write-Host '     removed:' $_.DisplayName; Remove-NetFirewallRule -Name $_.Name }"

echo 2/3  Opening port 5000 (the app)...
netsh advfirewall firewall delete rule name="Lecture Notes" >nul 2>&1
netsh advfirewall firewall add rule name="Lecture Notes" dir=in action=allow protocol=TCP localport=5000 profile=any

echo 3/3  Opening port 5001 (so the phone can find the laptop)...
netsh advfirewall firewall delete rule name="Lecture Notes find" >nul 2>&1
netsh advfirewall firewall add rule name="Lecture Notes find" dir=in action=allow protocol=UDP localport=5001 profile=any

echo.
echo ============================================================
echo  Done! Now restart "Start Lecture App.bat" and try the phone.
echo ============================================================
pause
