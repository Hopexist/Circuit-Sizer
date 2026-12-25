#!/usr/bin/env bash
# Installs ngspice (if missing) and a Python environment in .venv. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v ngspice >/dev/null; then
  if command -v apt-get >/dev/null; then
    SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO=sudo
    $SUDO apt-get update -qq
    $SUDO apt-get install -y -qq ngspice
  elif command -v brew >/dev/null; then
    brew install ngspice
  else
    echo "Install ngspice from https://ngspice.sourceforge.io and re-run." >&2
    exit 1
  fi
fi

[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -e '.[dev]'
echo "Ready. Next: . .venv/bin/activate && circuit-sizer ui"
