@echo off
rem Makes Windows start RoadSense by itself, so it comes back after a power cut or a restart with nobody there:
rem   - the website when Windows starts (even before anyone signs in),
rem   - the detector when this user signs in (the camera, the microphone and the graphics card need a signed-in user).
rem Run it once, as administrator (right-click, Run as administrator). uninstall_autostart.bat takes it away again.
setlocal
cd /d "%~dp0"
net session >nul 2>&1
if errorlevel 1 (
  echo Please right-click this file and choose "Run as administrator".
  pause
  exit /b 1
)
set "WEB=%~dp0web\run_website.bat"
set "DET=%~dp0detector\start_detector.bat"
if not exist "%WEB%" ( echo Not found: %WEB% & pause & exit /b 1 )
if not exist "%DET%" ( echo Not found: %DET% & pause & exit /b 1 )

schtasks /Create /F /TN "RoadSense\Website" /SC ONSTART /RU SYSTEM /RL HIGHEST /TR "\"%WEB%\""
schtasks /Create /F /TN "RoadSense\Detector" /SC ONLOGON /RU "%USERDOMAIN%\%USERNAME%" /IT /RL HIGHEST /TR "\"%DET%\""
echo.
echo Done. The website starts with Windows, the detector when %USERNAME% signs in.
echo For a gate laptop with nobody there, also let Windows sign in by itself (search "netplwiz").
echo To start them now without restarting:  schtasks /Run /TN "RoadSense\Website"   and   schtasks /Run /TN "RoadSense\Detector"
pause
