# Tells Windows which graphics chip each part of RoadSense uses. It is the same setting as Windows Settings >
# System > Display > Graphics:
#   - the detector's Python runs on the RTX (High performance): YOLO, the plate reader and the horn model;
#   - Chrome and Edge, which draw the website, run on the laptop's built-in graphics (Power saving),
# so the website stays smooth while the detector works, instead of the two sharing one graphics card.
# start_roadsense.bat runs this each time (it only changes what is not set yet). By hand, in PowerShell:
#   .\gpu_setup.ps1           set it, and show what each part uses
#   .\gpu_setup.ps1 -Undo     give the choice back to Windows
# Chrome and Edge take the new setting the next time they start (close every window of them first).
param([switch]$Undo, [switch]$Quiet)

$key = 'HKCU:\Software\Microsoft\DirectX\UserGpuPreferences'      # (this user only: no Administrator needed)
if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
$changed = New-Object System.Collections.Generic.List[string]
$seen = @{}

function Set-Pref([string]$exe, [int]$pref, [string]$what) {
  if (-not $exe -or -not (Test-Path -LiteralPath $exe)) { return }
  $exe = (Resolve-Path -LiteralPath $exe).Path
  if ($seen.ContainsKey($exe)) { return }
  $seen[$exe] = $true
  if ($Undo) {
    Remove-ItemProperty -Path $key -Name $exe -ErrorAction SilentlyContinue
    if (-not $Quiet) { "  {0,-34} Windows decides again" -f $what }
    return
  }
  $want = "GpuPreference=$pref;"
  $now = (Get-ItemProperty -Path $key -Name $exe -ErrorAction SilentlyContinue).$exe
  if ($now -ne $want) {
    New-ItemProperty -Path $key -Name $exe -Value $want -PropertyType String -Force | Out-Null
    $changed.Add($what)
  }
  if (-not $Quiet) {
    "  {0,-34} {1}" -f $what, $(if ($pref -eq 2) { 'RTX (High performance)' } else { 'built-in graphics (Power saving)' })
  }
}

if (-not $Quiet) { if ($Undo) { 'Graphics for RoadSense:' } else { 'Graphics for RoadSense (Windows Settings > System > Display > Graphics):' } }

# The detector. A virtual environment's python.exe starts the Python it was made from, which does the actual
# work, so both get the RTX.
$venvPy = Join-Path $PSScriptRoot 'detector\.venv\Scripts\python.exe'
Set-Pref $venvPy 2 'Detector (its python.exe)'
if (Test-Path -LiteralPath $venvPy) {
  $base = & $venvPy -c "import sys; print(getattr(sys, '_base_executable', sys.executable))" 2>$null
  if ($base) { Set-Pref ($base | Select-Object -First 1).Trim() 2 'Detector (the Python it runs on)' }
}

# The browsers that show the website.
$browsers = @(
  @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", 'Chrome'),
  @("${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", 'Chrome'),
  @("$env:LocalAppData\Google\Chrome\Application\chrome.exe", 'Chrome'),
  @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", 'Edge'),
  @("$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe", 'Edge'))
foreach ($b in $browsers) { Set-Pref $b[0] 1 ($b[1] + ' (shows the website)') }

if ($Undo) { return }

# The laptop must be in its hybrid (Optimus) graphics mode for this to work. In "discrete only" mode (the MUX
# switch in PredatorSense) Windows only has the RTX, and everything runs on it whatever is set here.
$cards = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'OK' } | ForEach-Object { $_.Name })
$intel = $cards | Where-Object { $_ -match 'Intel|AMD Radeon\(TM\) Graphics|Radeon Graphics' }
$nvidia = $cards | Where-Object { $_ -match 'NVIDIA' }
if (-not $intel) {
  'NOTE: only ' + ($(if ($nvidia) { $nvidia -join ', ' } else { 'one graphics chip' })) + ' is switched on, so the website and the detector'
  '      still share it. In PredatorSense, set the GPU mode to Optimus (hybrid), restart the laptop, then start RoadSense again.'
} elseif (-not $nvidia) {
  'NOTE: the RTX is not showing in Windows. Plug the laptop in, check the NVIDIA driver, and restart; the detector'
  '      runs on the processor until then (much slower).'
}

if ($changed.Count -gt 0) {
  'Set now: ' + ($changed -join ', ') + '.'
  'Close every Chrome and Edge window and open them again, so they move to the built-in graphics.'
}
