@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "UV=tools\uv.exe"
if exist "%UV%" goto run
set "UV=%USERPROFILE%\.local\bin\uv.exe"
if exist "%UV%" goto run
set "UV=uv.exe"
where uv.exe >nul 2>nul && goto run
echo Download the Windows ZIP from Releases, or install uv for a source build.
pause
exit /b 1
:run
echo Starting D7 Editor. First launch downloads Python and packages. Keep this window open.
"%UV%" run --frozen --python 3.14 python -m editor %*
if not errorlevel 1 exit /b 0
echo Setup or startup failed. See the error above and README.md.
pause
exit /b 1
