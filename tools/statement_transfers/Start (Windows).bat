@echo off
rem Double-click to start the statement checker. Keep this window open while you use it.
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py
if not defined PY (where python >nul 2>nul && set PY=python)
if not defined PY (
  echo Python is not installed. Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
if not exist "private\.installed" (
  echo First run: installing what the app needs...
  %PY% -m pip install --user -r requirements.txt || (echo Install failed. & pause & exit /b 1)
  mkdir private 2>nul
  echo ok> "private\.installed"
)
%PY% app.py
pause
