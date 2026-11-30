@echo off
rem Double-click to start the statement checker. Keep this window open while you use it.
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY (where python >nul 2>nul && set PY=python)
if not defined PY goto nopython
set VPY=private\venv\Scripts\python.exe
if exist "%VPY%" if exist "private\.installed" goto run
echo First run: setting up (this takes a minute)...
if not exist private mkdir private
%PY% -m venv private\venv
if errorlevel 1 goto nopython
"%VPY%" -m pip install --quiet --upgrade pip >nul 2>nul
"%VPY%" -m pip install --quiet -r requirements.txt
if errorlevel 1 goto installfail
echo ok> "private\.installed"
:run
"%VPY%" app.py
pause
exit /b 0
:nopython
echo Python is not installed or not working.
echo Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then try again.
pause
exit /b 1
:installfail
echo Install failed. Check your internet connection and try again.
rmdir /s /q private\venv
pause
exit /b 1
