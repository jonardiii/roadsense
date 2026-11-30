@echo off
rem Puts the whole RoadSense system (website and detector) on GitHub, from this folder.
rem   - first time: makes the Git repository here and asks for your GitHub repository's address
rem   - every time after: saves what changed and sends it
rem It never sends secrets or records (.gitignore keeps them out: detector_config.json with the camera's password and
rem the API key, web\instance with the database, its key and the evidence, the .venv), and it stops if one would go.
rem Keep the GitHub repository PRIVATE. Needs Git for Windows (git-scm.com); the first push opens a GitHub sign-in.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
where git >nul 2>&1 || (
  echo Git is not installed. Install it from https://git-scm.com/download/win , then run this again.
  pause
  exit /b 1
)
if not exist .git (
  git init
  git symbolic-ref HEAD refs/heads/main
)
rem who you are, for the history (asked once)
git config user.name >nul 2>&1 || (
  set /p GN=Your name for the history:
  git config user.name "!GN!"
)
git config user.email >nul 2>&1 || (
  set /p GE=The email of your GitHub account:
  git config user.email "!GE!"
)

rem no warnings about line endings (Windows keeps its own; .gitattributes keeps the .bat files right)
git config core.safecrlf false
rem files saved earlier that .gitignore now keeps out (like the live feed's video pieces) leave GitHub's copy
for /f "delims=" %%f in ('git ls-files -ci --exclude-standard 2^>nul') do git rm -q --cached "%%f"
git add -A
rem ---- safety: no secrets or records
set "BAD="
for /f "delims=" %%f in ('git diff --cached --name-only --diff-filter^=ACMRT') do (
  echo %%f| findstr /i /r "detector_config\.json detector_config[^.] instance/ secret_key \.db$ \.venv/ \.env$ detector/live/" >nul && (
    echo   NOT SENT, it is private: %%f
    set "BAD=1"
  )
)
rem ---- a password written inside a camera address (rtsp://name:password@...) in a file going up
rem (the tests' own made-up camera addresses, which check that passwords are hidden, are left out of this check)
for /f "delims=" %%f in ('git grep --cached -I -l -E "rtsp://[A-Za-z0-9._-]+:[^@/ ]{4,}@[0-9]" -- . ":(exclude)*/tests/*" 2^>nul') do (
  echo   A camera password may be written in: %%f
  set "BAD=1"
)
rem ---- the detector's API key written in a file going up ("api_key": "...", a real one is long)
for /f "delims=" %%f in ('git grep --cached -I -l -E "api_key.{0,4}: *.[A-Za-z0-9_-]{30,}" -- . ":(exclude)*/tests/*" 2^>nul') do (
  echo   The detector's API key may be written in: %%f
  set "BAD=1"
)
rem ---- GitHub refuses a file over 100 MB
for /f "delims=" %%f in ('git diff --cached --name-only --diff-filter^=ACMRT') do (
  set "P=%%f"
  set "P=!P:/=\!"
  for %%s in ("!P!") do if %%~zs GTR 95000000 (
    echo   Too big for GitHub ^(over 95 MB^): %%f
    set "BAD=1"
  )
)
if defined BAD (
  git reset -q
  echo.
  echo Nothing was sent. Move those files out, or add them to .gitignore, then run this again.
  pause
  exit /b 1
)

git diff --cached --quiet && (
  echo Nothing changed since the last time.
) || (
  git commit -q -m "RoadSense: website and detector, %date% %time:~0,5%"
  echo Saved:
  git log -1 --stat --format="  %%s" | findstr /v /r "^$"
)

git remote get-url origin >nul 2>&1 || (
  echo.
  echo Make an EMPTY PRIVATE repository on github.com ^(New repository, Private, no README^), then
  set /p URL=paste its address here, like https://github.com/yourname/roadsense.git :
  git remote add origin "!URL!"
)
rem ---- earlier saves that still hold what must not be on GitHub (the live feed's video pieces, a private file):
rem      the history is replaced by one fresh save of this folder, so they leave GitHub too
set "FORCE="
set "OLD="
for /f "delims=" %%f in ('git log --all --name-only --oneline 2^>nul ^| findstr /i /r "detector_config\.json detector_config[^.] instance/ secret_key \.db$ \.venv/ \.env$ detector/live/"') do set "OLD=1"
rem      (and a camera password or the API key written in a file in any earlier save)
for /f "delims=" %%c in ('git log --all --oneline -G "rtsp://[A-Za-z0-9._-]+:[^@/ ]{4,}@[0-9]|api_key.{0,4}: *.[A-Za-z0-9_-]{30,}" -- . ":(exclude)*/tests/*" 2^>nul') do set "OLD=1"
if defined OLD (
  echo.
  echo Earlier saves still hold what should not be on GitHub: the live feed's video, or a password or key.
  echo They are out of this save, but still in the history. To take them off GitHub too, the history is
  echo replaced by one fresh save of this folder. Your files here stay exactly as they are.
  choice /c YN /m "Replace the history with one fresh save"
  if not errorlevel 2 (
    git checkout -q --orphan fresh
    git commit -q -m "RoadSense: website and detector"
    git branch -D main >nul
    git branch -m main
    git reflog expire --expire=now --all
    git gc -q --prune=now
    set "FORCE=--force"
    echo Fresh save made.
  )
)
git push !FORCE! -u origin main
if errorlevel 1 (
  echo.
  echo GitHub did not take it.
  echo  - "Authentication failed": sign in to GitHub in the window that opens, then run this again.
  echo  - "rejected" or "fetch first": the GitHub repository already has something in it. Either
  echo      keep both:   git pull --rebase origin main     then run this again, or
  echo      if it is only an older copy of RoadSense and this folder should replace it:
  echo                   git push --force -u origin main   ^(the older copy's history on GitHub is replaced^)
  pause
  exit /b 1
)
echo.
echo On GitHub now. Next time, just run this again.
pause
