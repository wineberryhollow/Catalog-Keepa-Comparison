#!/bin/zsh

set -e
PROJECT_DIR="/Users/rebeccajohnson/Documents/AmazonBuyTrigger/CatalogKeepaComparison"
cd "$PROJECT_DIR"

[[ -f "$HOME/.zprofile" ]] && source "$HOME/.zprofile"
[[ -f "$HOME/.zshrc" ]] && source "$HOME/.zshrc"

PYTHON="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Python 3 is required. Install it, then double-click this file again."
  read -r
  exit 1
fi

if [[ -z "${KEEPA_API_KEY:-}" ]]; then
  echo "KEEPA_API_KEY is not set. Add it to ~/.zshrc, then double-click again."
  read -r
  exit 1
fi

"$PYTHON" app.py &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT INT TERM
sleep 1
open "http://localhost:${PORT:-8765}"
wait "$SERVER_PID"
