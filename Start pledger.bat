@echo off
rem Start pledger: double-click this file. The first time, it also installs pledger
rem (a few minutes). It then opens pledger in the browser. Leave this window open while
rem you use pledger: Save & Quit, at the top right of the app, stops it and closes it.
rem Anything after the name is passed on, e.g. "Start pledger.bat" --port 8001
setlocal
title pledger
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 goto no_python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if errorlevel 1 goto old_python

if exist ".venv\Scripts\pledger-web.exe" goto run
echo Installing pledger, only this first time. It takes a few minutes...
echo.
if exist ".venv\Scripts\python.exe" goto install
py -3 -m venv .venv
if errorlevel 1 goto failed
:install
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e ".[web]"
if errorlevel 1 goto failed
echo.
echo pledger is installed.
echo.

:run
".venv\Scripts\pledger-web.exe" --open %*
if errorlevel 1 pause
exit /b

:no_python
echo pledger needs Python, which isn't installed. To install it, open PowerShell and run:
echo.
echo     winget install Python.Python.3.13
echo.
echo or download it from https://www.python.org/downloads/ and, in its installer, tick
echo "Add python.exe to PATH". Then double-click "Start pledger.bat" again.
echo.
pause
exit /b 1

:old_python
echo pledger needs Python 3.10 or newer. To install a newer one, open PowerShell and run:
echo.
echo     winget install Python.Python.3.13
echo.
echo Then double-click "Start pledger.bat" again.
echo.
pause
exit /b 1

:failed
echo.
echo pledger could not be installed: see the messages above. Check that you are connected
echo to the internet and double-click "Start pledger.bat" again.
echo.
pause
exit /b 1
