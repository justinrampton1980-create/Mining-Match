#!/bin/bash
# Double-click (Mac) or run (Linux) to start the statement checker. Keep this window open while you use it.
cd "$(dirname "$0")" || exit 1
pause() { read -r -p "Press Enter to close." _; }
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed. Get it from https://www.python.org/downloads/"
  pause; exit 1
fi
PY=private/venv/bin/python
if [ ! -x "$PY" ] || [ ! -f private/.installed ]; then
  echo "First run: setting up (this takes a minute)..."
  mkdir -p private
  if ! python3 -m venv private/venv; then
    echo "Could not set up Python. On Linux run: sudo apt install python3-venv  then try again."
    pause; exit 1
  fi
  "$PY" -m pip install --quiet --upgrade pip >/dev/null 2>&1
  if ! "$PY" -m pip install --quiet -r requirements.txt; then
    echo "Install failed. Check your internet connection and try again."
    rm -rf private/venv; pause; exit 1
  fi
  command -v tesseract >/dev/null 2>&1 || echo "Note: to read screenshots and photos, install Tesseract (Mac: brew install tesseract, Linux: sudo apt install tesseract-ocr)."
  touch private/.installed
fi
"$PY" app.py
