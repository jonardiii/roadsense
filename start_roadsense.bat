@echo off
rem Starts the whole RoadSense system at once: the website, then the detector, each in its own window
rem (both start themselves again if they ever stop). Double-click it, or run  .\start_roadsense.bat
rem To stop everything: stop_roadsense.bat
setlocal
cd /d "%~dp0"
rem the website sits behind Tailscale Funnel: build its links with https and the public name
set "ROADSENSE_PROXY=1"

rem the detector on the RTX, the browser that shows the website on the built-in graphics (gpu_setup.ps1)
if exist "%~dp0gpu_setup.ps1" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0gpu_setup.ps1" -Quiet

call :running "serve.py"
if defined FOUND (
  echo The website is already running.
) else (
  echo Starting the website...
  start "RoadSense Website" cmd /k "title RoadSense Website && call "%~dp0web\run_website.bat""
  rem give it a moment to open, so the detector's first message finds it
  timeout /t 8 /nobreak >nul
)

call :running "run_forever.py"
if defined FOUND (
  echo The detector is already running.
) else (
  echo Starting the detector...
  start "RoadSense Detector" cmd /k "title RoadSense Detector && call "%~dp0detector\start_detector.bat""
)

echo.
echo On this laptop:   http://localhost:5000
where tailscale >nul 2>&1 && (
  echo On the internet:  turned on by Tailscale Funnel, if it is on:
  tailscale funnel status 2>nul | findstr /i "https://"
)
echo.
echo The two windows show what each part is doing. Close this one whenever you like.
echo To stop everything: stop_roadsense.bat
pause
exit /b 0

:running
rem FOUND=1 when a Python process with this script in its command line is running
set "FOUND="
set "RS_WHAT=%~1"
for /f %%n in ('powershell -NoProfile -Command "@(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match [regex]::Escape($env:RS_WHAT) }).Count"') do if not "%%n"=="0" set "FOUND=1"
exit /b 0
