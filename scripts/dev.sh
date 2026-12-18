#!/bin/bash
# Start SoloStudio for development: backend (8765) + web dev server (5173).
#   scripts/dev.sh            real models
#   scripts/dev.sh --mock     placeholder engine (no GPU), data in ./projects-mock
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "${1:-}" = "--mock" ]; then
    export SOLOSTUDIO_ENGINE=mock
    export SOLOSTUDIO_HOME="${SOLOSTUDIO_HOME:-$PWD/projects/mock}"
fi

[ -d web/node_modules ] || (cd web && npm install)

uv run solostudio serve &
BACK=$!
(cd web && npm run dev) &
WEB=$!
trap 'kill $BACK $WEB 2>/dev/null || true' EXIT INT TERM
echo
echo "  SoloStudio → http://127.0.0.1:5173"
echo
wait
