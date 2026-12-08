#!/usr/bin/env bash
# Runs the whole console on this Mac or Linux computer: upload data, fine-tune a Qwen model for real (NVIDIA GPU,
# Apple Silicon or CPU), evaluate, approve, deploy and chat with it, all in the browser.
#
#   bash scripts/run-local.sh            # from the repository folder
#
# Needs Python 3.10-3.13 and Node.js 20 or later. The first run installs everything into .venv-local and
# web/node_modules. Data, jobs and adapters stay in local-data/ on this computer.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
API_PORT="${API_PORT:-8000}"; WEB_PORT="${WEB_PORT:-3000}"
VENV="$ROOT/.venv-local"; PY="$VENV/bin/python"; DATA="$ROOT/local-data"
mkdir -p "$DATA"
command -v node >/dev/null || { echo "Node.js is not installed. Get the LTS version from https://nodejs.org"; exit 1; }

if [ ! -x "$PY" ]; then
  echo "== Creating the Python environment (.venv-local)"
  python3 -m venv "$VENV"
  "$PY" -m pip install --upgrade pip
  "$PY" -m pip install -r api/requirements.txt -r examples/qwen-finetune/requirements.txt || { rm -rf "$VENV"; exit 1; }
fi
"$PY" -c "import torch; d='cuda' if torch.cuda.is_available() else 'mps' if torch.backends.mps.is_available() else 'cpu'; print('PyTorch', torch.__version__, '| device:', d)"
[ -d web/node_modules ] || (cd web && npm install)

export AUTH_MODE=mock STORAGE_ADAPTER=local TRAINING_ADAPTER=local SERVING_ADAPTER=local GATEWAY_ADAPTER=local
export LOCAL_DATA_DIR="$DATA" DATABASE_URL="sqlite:///$DATA/console.db" PUBLIC_API_URL="http://localhost:$API_PORT"
export CORS_ORIGINS="http://localhost:$WEB_PORT" COLLECT_INTERVAL=60 NEXT_PUBLIC_API_URL="http://localhost:$API_PORT"

echo "== Starting the API on port $API_PORT (log: local-data/api.log)"
(cd api && exec "$PY" -m uvicorn app.main:app --port "$API_PORT") > "$DATA/api.log" 2>&1 &
API_PID=$!
trap 'kill $API_PID ${WEB_PID:-} 2>/dev/null; pkill -P ${WEB_PID:-0} 2>/dev/null; echo "Stopped. Your data is in $DATA"' EXIT
"$PY" scripts/local_setup.py --api "http://localhost:$API_PORT" || { tail -30 "$DATA/api.log"; exit 1; }

echo "== Starting the web console on port $WEB_PORT (log: local-data/web.log)"
(cd web && exec npx next dev -p "$WEB_PORT") > "$DATA/web.log" 2>&1 &
WEB_PID=$!
sleep 6
(command -v open >/dev/null && open "http://localhost:$WEB_PORT") || (command -v xdg-open >/dev/null && xdg-open "http://localhost:$WEB_PORT") || true
echo
echo "The console is at http://localhost:$WEB_PORT"
echo "Sign in as dev@harbourbank.test, open the project my-lab, and follow the six steps at the top of the page."
echo "Press Ctrl+C to stop."
wait $API_PID
