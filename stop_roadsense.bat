@echo off
rem Stops the whole RoadSense system: the website and the detector, and the windows that would start them again.
rem The database, evidence and settings are not touched. Start again with start_roadsense.bat
setlocal
echo Stopping RoadSense...
rem first the windows that restart them (run_website.bat, start_detector.bat), then the programs themselves
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process; $w = $p | Where-Object { $_.Name -eq 'cmd.exe' -and $_.CommandLine -match 'run_website\.bat|start_detector\.bat' }; $w | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep -Milliseconds 500; $py = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'serve\.py|run_forever\.py|run_detector\.py' }; $py | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; 'Stopped: {0} window(s), {1} program(s).' -f @($w).Count, @($py).Count"
echo.
echo The website is now offline (also on the internet: Tailscale shows an error page until it runs again).
echo To take the internet address away as well:  tailscale funnel --https=443 off   (in an Administrator PowerShell)
pause
