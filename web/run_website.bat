@echo off
rem Starts the RoadSense website (Waitress) and starts it again if it ever stops.
rem install_autostart.bat (one folder up) makes Windows run this at startup.
rem It uses the project's own Python environment, the first one there is of:
rem   web\.venv,  .venv in the folder above,  detector\.venv (the one the detector and the website share).
cd /d "%~dp0"
set "PY=python"
if exist "%~dp0..\detector\.venv\Scripts\python.exe" set "PY=%~dp0..\detector\.venv\Scripts\python.exe"
if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
echo Using %PY%
:again
"%PY%" serve.py %*
echo The website stopped. Starting it again in 5 seconds...
timeout /t 5 /nobreak >nul
goto again
