@echo off
rem Update pledger to its latest version: double-click this file while pledger is closed.
rem Your data, in the info folder, is never touched.
setlocal
title Update pledger
cd /d "%~dp0"

tasklist /fi "imagename eq pledger-web.exe" 2>nul | find /i "pledger-web.exe" >nul
if not errorlevel 1 goto running
where git >nul 2>nul
if errorlevel 1 goto no_git

echo Getting the latest version of pledger...
echo.
git pull --ff-only
if errorlevel 1 goto pull_failed
echo.
if not exist ".venv\Scripts\python.exe" goto not_installed
echo Installing what it needs...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e ".[web]"
if errorlevel 1 goto install_failed
echo.
echo pledger is up to date. Double-click "Start pledger.bat" to use it.
echo.
pause
exit /b

:running
echo pledger is running: close it first with Save ^& Quit, at the top right of the app,
echo then double-click "Update pledger.bat" again.
echo.
pause
exit /b 1

:no_git
echo Updating pledger needs Git, which isn't installed. To install it, open PowerShell and run:
echo.
echo     winget install Git.Git
echo.
echo Then double-click "Update pledger.bat" again.
echo.
pause
exit /b 1

:pull_failed
echo.
echo pledger could not be updated: see the messages above. Check that you are connected to
echo the internet. If it says that local changes would be overwritten, a file of pledger
echo itself was changed (your data, in the info folder, never is).
echo.
pause
exit /b 1

:not_installed
echo pledger is up to date. Double-click "Start pledger.bat" to install it and use it.
echo.
pause
exit /b

:install_failed
echo.
echo What pledger needs could not be installed: see the messages above, and try again.
echo.
pause
exit /b 1
