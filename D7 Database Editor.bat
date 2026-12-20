@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "UV_PROJECT_ENVIRONMENT=.venv"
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
echo Checking D7 Editor setup. First launch downloads Python and packages.
"%UV%" sync --frozen --python 3.14
if errorlevel 1 goto failed
if defined D7_DEBUG goto debug
if not exist ".venv\Scripts\pythonw.exe" goto debug
start "" ".venv\Scripts\pythonw.exe" -m editor %*
if not errorlevel 1 exit /b 0
:debug
".venv\Scripts\python.exe" -m editor %*
if not errorlevel 1 exit /b 0
:failed
echo Setup or startup failed. See the error above and README.md.
pause
exit /b 1
