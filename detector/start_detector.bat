@echo off
rem Starts the RoadSense detector and keeps it running (restarts it after a crash or a frozen camera).
rem To start it automatically: Task Scheduler > Create Task > Trigger "At log on" > Action: this file.
cd /d "%~dp0"
rem the project's own Python environment: detector\.venv, or .venv in the folder above (D:\roadsense-web\.venv)
set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%~dp0.venv\Scripts\python.exe" if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
"%PY%" run_forever.py --config detector_config.json
