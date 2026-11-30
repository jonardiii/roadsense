@echo off
rem Installs everything RoadSense needs, the website and the detector, into one Python environment:
rem detector\.venv (the one VS Code uses, and the website and the detector share).
rem   1. stops whatever is still using that environment (Windows does not let a file in use be replaced),
rem      and makes detector\.venv if there is none or it is broken (a working one is kept as it is)
rem   2. PyTorch for the graphics card (NVIDIA, CUDA 12.4) first, so nothing puts the slow processor-only one instead
rem   3. the detector's packages (detector\requirements.txt), then the website's (web\requirements*.txt)
rem      EasyOCR asks for "opencv-python-headless", a second copy of OpenCV without windows; it would overwrite the
rem      detector's opencv-python (the detector shows its window with it), so EasyOCR's other packages are installed
rem      without that one, and a broken or mixed OpenCV is put right
rem   4. a check that each part loads, and that the graphics card is seen
rem It needs the internet; PyTorch alone is about 2.5 GB the first time.
setlocal
cd /d "%~dp0"
set "ENV=%CD%\detector\.venv"
set "VPY=%ENV%\Scripts\python.exe"
set "USING=%TEMP%\roadsense_using.txt"
set "STOPPED="

echo.
echo ===== 1/4  The environment: %ENV%
rem ---- what still uses it: its python.exe (the website, the detector, flask run in VS Code), and the windows that
rem      start them again (web\run_website.bat, detector\start_detector.bat)
set "RS_ENV=%ENV%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$e=$env:RS_ENV + '\'; Get-CimInstance Win32_Process | Where-Object { ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($e, [StringComparison]::OrdinalIgnoreCase)) -or ($_.Name -eq 'cmd.exe' -and $_.CommandLine -match 'run_website\.bat|start_detector\.bat') } | ForEach-Object { '{0}  {1}' -f $_.ProcessId, $_.CommandLine }" > "%USING%" 2>nul
set "N=0"
for %%s in ("%USING%") do set "N=%%~zs"
if "%N%"=="0" goto check_free
echo These are still running RoadSense's Python:
type "%USING%"
echo.
choice /c YN /m "Stop them now (the website and the detector stop until you start them again)"
if errorlevel 2 goto check_free
schtasks /End /TN "RoadSense\Website" >nul 2>&1
schtasks /End /TN "RoadSense\Detector" >nul 2>&1
rem the windows first (so they do not start them again), then the rest; /T takes what each one started with it
for /f "usebackq tokens=1" %%p in (`findstr /l /i /c:".bat" "%USING%"`) do taskkill /F /T /PID %%p >nul 2>&1
for /f "usebackq tokens=1" %%p in ("%USING%") do taskkill /F /T /PID %%p >nul 2>&1
set "STOPPED=1"
timeout /t 2 /nobreak >nul

:check_free
set "LOCKED="
call :in_use "%VPY%"
call :in_use "%ENV%\Lib\site-packages\cv2\cv2.pyd"
if not defined LOCKED goto env_free
echo.
echo Something is still using RoadSense's Python, so Windows does not let it be changed.
echo   - In VS Code, stop "flask run" in the terminal (Ctrl+C), or close VS Code.
echo   - Close the website's and the detector's windows.
echo   - If RoadSense starts with Windows (install_autostart.bat), right-click install_all.bat and choose
echo     "Run as administrator", or restart the laptop and run this before starting RoadSense.
pause
exit /b 1

:env_free
rem ---- a working environment is kept as it is (with everything in it); only a missing or broken one is made again
"%VPY%" -c "import sys" >nul 2>&1
if not errorlevel 1 (
  echo Already there, and it works.
  goto env_ready
)
set "PY="
set "BASE="
if exist "%ENV%\pyvenv.cfg" for /f "tokens=1,* delims== " %%a in ('findstr /b /i "home" "%ENV%\pyvenv.cfg"') do set "BASE=%%b"
if defined BASE if exist "%BASE%\python.exe" set "PY=%BASE%\python.exe"
if not defined PY ( where py >nul 2>&1 && set "PY=py -3" )
if not defined PY ( where python >nul 2>&1 && set "PY=python" )
if not defined PY (
  echo Python was not found. Install Python 3.12 from python.org ^(tick "Add python.exe to PATH"^), then run this again.
  pause
  exit /b 1
)
if "%PY:~0,3%"=="py " ( %PY% -m venv "%ENV%" ) else ( "%PY%" -m venv "%ENV%" )
"%VPY%" -c "import sys" >nul 2>&1
if errorlevel 1 (
  echo Could not make %ENV%.
  pause
  exit /b 1
)

:env_ready
"%VPY%" -m pip install --upgrade pip
if errorlevel 1 goto failed

echo.
echo ===== 2/4  PyTorch for the graphics card
"%VPY%" -c "import torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)" >nul 2>&1
if errorlevel 1 (
  "%VPY%" -m pip install --upgrade --force-reinstall torch torchvision --index-url https://download.pytorch.org/whl/cu124
  if errorlevel 1 goto failed
) else (
  echo Already installed, and it sees the graphics card.
)

echo.
echo ===== 3/4  The detector's and the website's packages
rem detector\requirements.txt without its EasyOCR line, then EasyOCR and its packages without opencv-python-headless
findstr /v /i /b /c:"easyocr" detector\requirements.txt > "%TEMP%\roadsense_req.txt"
"%VPY%" -m pip install -r "%TEMP%\roadsense_req.txt"
if errorlevel 1 goto failed
"%VPY%" -m pip install --no-deps "easyocr>=1.7.1"
if errorlevel 1 goto failed
"%VPY%" -m pip install scikit-image python-bidi PyYAML Shapely pyclipper ninja
if errorlevel 1 goto failed
"%VPY%" -m pip install -r web\requirements.txt
if errorlevel 1 goto failed
if exist web\requirements-extra.txt "%VPY%" -m pip install -r web\requirements-extra.txt
if errorlevel 1 goto failed
rem one OpenCV only, the one with windows, and whole (an install stopped half way can leave it mixed)
"%VPY%" -c "import re, sys, cv2, importlib.metadata as m; d = {(x.metadata['Name'] or '').lower() for x in m.distributions()}; ok = 'opencv-python' in d and 'opencv-python-headless' not in d and m.version('opencv-python').startswith(cv2.__version__) and re.search(r'GUI:\s+(?!NONE)\S', cv2.getBuildInformation()); sys.exit(0 if ok else 1)" >nul 2>&1
if not errorlevel 1 goto opencv_ok
echo Putting OpenCV right (one copy, with windows)...
"%VPY%" -m pip uninstall -y opencv-python-headless >nul 2>&1
"%VPY%" -m pip install --force-reinstall --no-deps "opencv-python>=4.9"
if errorlevel 1 goto failed
:opencv_ok

echo.
echo ===== 4/4  Checking that every part loads
"%VPY%" -c "import importlib; [print('  ok ', m, getattr(importlib.import_module(m), '__version__', '')) for m in ('flask', 'waitress', 'segno', 'pywebpush', 'cv2', 'numpy', 'scipy', 'ultralytics', 'easyocr', 'sounddevice', 'soundfile', 'imageio_ffmpeg', 'requests', 'torch')]"
if errorlevel 1 goto failed
"%VPY%" -c "import torch; print('  graphics card:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'NOT SEEN (the detector would use the processor; update the NVIDIA driver)')"
echo.
echo All installed, in %ENV%
if defined STOPPED echo The website and the detector were stopped: start them again.
echo Start the website:  web\run_website.bat      Start the detector:  detector\start_detector.bat
echo In VS Code's terminal (with "(.venv)"):  python -m flask --app roadsense run
pause
exit /b 0

:failed
echo.
echo Something did not install. Scroll up for the red error, and check the internet connection.
pause
exit /b 1

:in_use
rem LOCKED=1 when the file is there and something has it open (Windows refuses to open it for writing)
if not exist "%~1" exit /b 0
2>nul (call;>>"%~1") || set "LOCKED=1"
exit /b 0
