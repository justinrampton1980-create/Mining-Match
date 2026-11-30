#!/bin/bash
# Double-click (Mac) or run (Linux) to start the statement checker. Keep this window open while you use it.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed. Get it from https://www.python.org/downloads/"
  read -r -p "Press Enter to close." _; exit 1
fi
if [ ! -f private/.installed ]; then
  echo "First run: installing what the app needs..."
  python3 -m pip install --user -r requirements.txt || { echo "Install failed."; read -r -p "Press Enter to close." _; exit 1; }
  command -v tesseract >/dev/null 2>&1 || echo "Note: install Tesseract to read screenshots and photos (Mac: brew install tesseract, Linux: sudo apt install tesseract-ocr)."
  mkdir -p private && touch private/.installed
fi
python3 app.py
