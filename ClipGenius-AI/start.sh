#!/usr/bin/env bash
# Start ClipGenius AI and open it in your browser. Press Ctrl+C to stop.
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -x backend/.venv/bin/python ]]; then
  echo "ClipGenius AI is not set up yet. Running ./setup.sh first…"
  ./setup.sh
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
cd backend
exec .venv/bin/python -m clipgenius "$@"
