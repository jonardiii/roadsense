@echo off
rem Stops Windows from starting RoadSense by itself (install_autostart.bat). Run as administrator.
schtasks /End /TN "RoadSense\Website" >nul 2>&1
schtasks /End /TN "RoadSense\Detector" >nul 2>&1
schtasks /Delete /F /TN "RoadSense\Website"
schtasks /Delete /F /TN "RoadSense\Detector"
pause
