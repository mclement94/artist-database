#!/bin/bash
# Artist Database: double-click to start (Mac).
# First run: creates a private Python environment and installs everything
# (a few minutes). Later runs start in seconds.
cd "$(dirname "$0")" || exit 1

fail() { echo; echo "❌ $1"; echo; read -n 1 -s -r -p "Press any key to close…"; exit 1; }

PY=""
for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3 ; do
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -z "$PY" ] && fail "Python 3 is not installed. Install it from https://www.python.org/downloads/ and try again."

if [ ! -x "venv/bin/python" ]; then
  echo "First start: setting up (this takes a few minutes)…"
  "$PY" -m venv venv || { rm -rf venv; fail "Could not set up Python. Install Python from https://www.python.org/downloads/ (the big yellow button), then double-click start.command again."; }
fi

# Install/update libraries only when requirements.txt changed
STAMP="venv/.requirements-installed"
if [ ! -f "$STAMP" ] || [ requirements.txt -nt "$STAMP" ]; then
  echo "Installing libraries…"
  venv/bin/python -m pip install --upgrade pip -q
  venv/bin/python -m pip install -r requirements.txt -q || fail "Installing libraries failed (check your internet connection)."
  echo "Installing the PDF engine (Chromium)…"
  venv/bin/python -m playwright install chromium || fail "Installing Chromium failed."
  touch "$STAMP"
fi

[ -f ".env" ] || { cp .env.example .env; echo "Created .env."; }

echo
echo "Starting… (keep this window open; close it to stop the app)"
venv/bin/python app.py --open || fail "The app stopped because of an error (see above). Take a screenshot of this window and send it to whoever maintains the app."
