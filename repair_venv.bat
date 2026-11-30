@echo off
rem Repairs RoadSense's Python environments after the project folder was moved or copied, for example from C: to D:.
rem A moved .venv still points at its old place, so "pip install" installs into the old one on C: and Activate
rem switches to the old one. For each environment there is (detector\.venv, .venv, web\.venv), this points it at
rem where it is now, with the same Python it was made with, keeps everything already installed in it (the detector's
rem graphics-card packages too), and installs what the website needs.
rem Stop the website and the detector first, and run it in a new window (not inside "(.venv)").
setlocal
cd /d "%~dp0"
if defined VIRTUAL_ENV (
  echo Please run this in a new window, without "(.venv)": type  deactivate  first, or open a new PowerShell.
  pause
  exit /b 1
)
set "FOUND="
if exist "detector\.venv\pyvenv.cfg" call :repair "%CD%\detector\.venv"
if exist ".venv\pyvenv.cfg" call :repair "%CD%\.venv"
if exist "web\.venv\pyvenv.cfg" call :repair "%CD%\web\.venv"
if not defined FOUND (
  echo No Python environment was found here. Make one with:  py -3 -m venv detector\.venv
)
echo.
echo Done. In VS Code, or a new PowerShell here, activate it with:  .\detector\.venv\Scripts\Activate.ps1
echo Install with  python -m pip install ...  (always "python -m pip", so it goes into the environment).
pause
exit /b 0

:repair
set "FOUND=1"
set "ENV=%~1"
echo.
echo ===== %ENV%
rem the Python this environment was made with (pyvenv.cfg, "home"), so what is installed in it keeps working
set "PY="
set "BASE="
for /f "tokens=1,* delims== " %%a in ('findstr /b /i "home" "%ENV%\pyvenv.cfg"') do set "BASE=%%b"
if defined BASE if exist "%BASE%\python.exe" set "PY=%BASE%\python.exe"
if not defined PY ( where py >nul 2>&1 && set "PY=py -3" )
if not defined PY ( where python >nul 2>&1 && set "PY=python" )
if not defined PY (
  echo Python was not found. Install Python from python.org, then run this again.
  exit /b 1
)
if "%PY:~0,3%"=="py " ( %PY% -m venv "%ENV%" ) else ( "%PY%" -m venv "%ENV%" )
if errorlevel 1 (
  echo Could not repair %ENV%. Is the website or the detector still running?
  exit /b 1
)
set "VPY=%ENV%\Scripts\python.exe"
rem pip, flask and waitress again, so their commands (pip.exe...) point here and no longer at C:
"%VPY%" -m pip install --upgrade --force-reinstall --no-deps pip
"%VPY%" -m pip install --force-reinstall --no-deps flask waitress
"%VPY%" -m pip install -r web\requirements.txt
if exist web\requirements-extra.txt "%VPY%" -m pip install -r web\requirements-extra.txt
"%VPY%" -c "import sys, flask; print('Repaired:', sys.executable); print('Flask', flask.__version__, 'from', flask.__file__)"
exit /b 0
