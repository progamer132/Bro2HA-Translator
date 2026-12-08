#!/bin/bash
# Double-click to start Bro2HA Translator on macOS.
# The first start downloads a private Python and the libraries into this folder.
set -e
cd "$(dirname "$0")"

fail() { echo; echo "ERROR: $1"; read -r -p "Press Enter to close..." _ || true; exit 1; }

[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 13 ] || fail "macOS 13 Ventura or newer is required."

export UV_PYTHON_INSTALL_DIR="$PWD/.uv/python"
UV="$(command -v uv || true)"
if [ -z "$UV" ]; then
    UV="$PWD/.uv/uv"
    if [ ! -x "$UV" ]; then
        echo "Installing uv (one time)..."
        curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$PWD/.uv" sh \
            || fail "could not download uv. Check the internet connection."
    fi
fi

if [ ! -f .venv/.installed ] || [ requirements.txt -nt .venv/.installed ]; then
    echo "Installing libraries (one time, a few minutes)..."
    "$UV" venv --clear --python 3.11 --python-preference only-managed .venv || fail "could not create Python environment."
    "$UV" pip install --python .venv/bin/python --only-binary :all: -r requirements.txt \
        || fail "could not install libraries."
    touch .venv/.installed
fi

.venv/bin/python app.py || fail "the app exited with an error (see above)."
