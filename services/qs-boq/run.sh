#!/usr/bin/env bash
# QS workbook: start the local app (macOS / Linux). Opens http://127.0.0.1:8091
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "Python 3.10 or newer is needed"; exit 1; }
[ -d .venv ] || "$PY" -m venv .venv
. .venv/bin/activate
pip install -q --upgrade pip >/dev/null
pip install -q -r requirements.txt
export SSL_CERT_FILE="${SSL_CERT_FILE:-$(python -m certifi)}"
export REQUESTS_CA_BUNDLE="${REQUESTS_CA_BUNDLE:-$SSL_CERT_FILE}"
[ -f .env ] || { cp .env.example .env; echo "Created .env: put your OPENAI_API_KEY in it, then run this again."; }
export JOBS_DIR=${JOBS_DIR:-$PWD/data/jobs} KNOWLEDGE_DIR=${KNOWLEDGE_DIR:-$PWD/data/knowledge} RATE_LIBRARY_DIR=${RATE_LIBRARY_DIR:-$PWD/data/rate-library}
mkdir -p "$JOBS_DIR" "$KNOWLEDGE_DIR" "$RATE_LIBRARY_DIR"
PORT=${PORT:-8091}
( sleep 3; (command -v open >/dev/null && open "http://127.0.0.1:$PORT") || (command -v xdg-open >/dev/null && xdg-open "http://127.0.0.1:$PORT") || true ) &
echo "QS workbook on http://127.0.0.1:$PORT  (Ctrl+C to stop)"
exec uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
