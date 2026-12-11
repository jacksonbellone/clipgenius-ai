#!/usr/bin/env bash
# ClipGenius AI setup. Safe to run more than once.
# It only installs into this folder (Python packages in backend/.venv) and,
# with your permission, installs FFmpeg and whisper.cpp through Homebrew.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"

bold() { printf "\033[1m%s\033[0m\n" "$*"; }
ok()   { printf "  \033[32m✓\033[0m %s\n" "$*"; }
warn() { printf "  \033[33m!\033[0m %s\n" "$*"; }
fail() { printf "  \033[31m✗\033[0m %s\n" "$*"; exit 1; }
ask()  { local r; read -r -p "  $1 [Y/n] " r </dev/tty || r=n; [[ -z "$r" || "$r" =~ ^[Yy] ]]; }

bold "ClipGenius AI setup"
echo

# 1. Platform -----------------------------------------------------------------
if [[ "$(uname)" != "Darwin" ]]; then
  warn "This setup script is written for macOS. On Linux, install ffmpeg and whisper.cpp yourself, then re-run."
fi
[[ "$(uname -m)" == "arm64" ]] && ok "Apple Silicon Mac detected" || warn "Not Apple Silicon: everything works, but transcription will be slower."

# 2. Homebrew tools ------------------------------------------------------------
need=()
command -v ffmpeg >/dev/null 2>&1 || [[ -x /opt/homebrew/bin/ffmpeg ]] || need+=(ffmpeg)
command -v whisper-cli >/dev/null 2>&1 || [[ -x /opt/homebrew/bin/whisper-cli ]] || need+=(whisper-cpp)
if (( ${#need[@]} )); then
  if ! command -v brew >/dev/null 2>&1; then
    fail "Missing: ${need[*]}. Install Homebrew first (https://brew.sh), then run ./setup.sh again."
  fi
  echo "  ClipGenius needs: ${need[*]} (free, open source)."
  if ask "Install them now with Homebrew?"; then
    brew install "${need[@]}"
  else
    fail "Cannot continue without: ${need[*]}. Install with: brew install ${need[*]}"
  fi
fi
ok "FFmpeg: $(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)"
ok "whisper.cpp: $(command -v whisper-cli || echo /opt/homebrew/bin/whisper-cli)"

# 3. Python ---------------------------------------------------------------------
PY=""
for c in python3.13 python3.12 python3.11 python3.14 python3.15 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
[[ -n "$PY" ]] || fail "Python 3.10 or newer is required. Install it with: brew install python"
ok "Python: $($PY --version)"

if [[ ! -x backend/.venv/bin/python ]]; then
  echo "  Creating Python environment in backend/.venv …"
  "$PY" -m venv backend/.venv
fi
backend/.venv/bin/python -m pip install --quiet --upgrade pip
backend/.venv/bin/python -m pip install --quiet -r backend/requirements.txt
ok "Python packages installed (only inside backend/.venv)"

# 4. Frontend -------------------------------------------------------------------
if [[ -f frontend/dist/index.html ]]; then
  ok "Interface is pre-built (Node.js not required)"
elif command -v npm >/dev/null 2>&1; then
  echo "  Building the interface …"
  (cd frontend && npm install --no-audit --no-fund && npm run build)
  ok "Interface built"
else
  fail "frontend/dist is missing and Node.js is not installed. Install Node (brew install node) and re-run."
fi

# 5. Speech model ----------------------------------------------------------------
MODEL_DIR="${CLIPGENIUS_HOME:-$HOME/ClipGenius}/models"
if [[ -f "$MODEL_DIR/ggml-base.en.bin" || -f "$MODEL_DIR/ggml-base.bin" ]]; then
  ok "Speech model already downloaded"
else
  echo "  The default speech model (Whisper 'base', ~142 MB) downloads from Hugging Face (the official"
  echo "  whisper.cpp repository) the first time it is needed."
  if ask "Download it now?"; then
    (cd backend && .venv/bin/python - <<'EOF'
from clipgenius import config, transcribe
from clipgenius.jobs import JobContext
config.ensure_dirs()
ctx = JobContext({"log": []})
last = [-1]
def progress(fraction=None, stage=None, message=None):
    if fraction is not None and int(fraction * 20) != last[0]:
        last[0] = int(fraction * 20); print(f"    {int(fraction * 100)}%", flush=True)
ctx.progress = progress
s = config.load_settings()
print("    saved to", transcribe.download_model(ctx, config.resolve_model_name(s["whisper_model"], s["language"])))
EOF
    )
    ok "Speech model ready"
  else
    warn "Skipped: it will download automatically when you process your first video."
  fi
fi

chmod +x start.sh "ClipGenius AI.command" 2>/dev/null || true
echo
bold "Setup complete."
echo "  Start the app with:  ./start.sh   (or double-click “ClipGenius AI.command” in Finder)"
