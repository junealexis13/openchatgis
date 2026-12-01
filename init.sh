#!/usr/bin/env bash
# Create a local virtualenv and start openchatgis. Does not use Docker.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PY=""
for candidate in python3.12 python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.13; do
  if command -v "$candidate" >/dev/null 2>&1; then
    PY="$(command -v "$candidate")"
    break
  fi
done
if [[ -z "$PY" ]]; then
  echo "Python 3.12 or 3.13 is required. On macOS: brew install python@3.12" >&2
  exit 1
fi

if [[ -x .venv/bin/python ]]; then
  ver="$(.venv/bin/python -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
  case "$ver" in
    3.12|3.13) ;;
    *)
      echo "Replacing .venv (Python ${ver}) with ${PY}."
      rm -rf .venv
      ;;
  esac
fi

if [[ ! -x .venv/bin/python ]]; then
  "$PY" -m venv .venv
fi

.venv/bin/python -m pip install --upgrade pip uv
.venv/bin/python -m uv pip install -r backend/requirements.txt

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "Created .env from .env.example."
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

export PYTHONDONTWRITEBYTECODE=1
export PYTHONUNBUFFERED=1
export PYTHONPATH="${ROOT}/backend"
export DJANGO_SETTINGS_MODULE=config.settings

"${ROOT}/.venv/bin/python" "${ROOT}/scripts/fetch_boundaries.py"

(
  cd backend
  "${ROOT}/.venv/bin/python" manage.py collectstatic --noinput
)

if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:8012 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port 8012 is already in use. Stop the Docker app first: docker compose stop" >&2
  exit 1
fi

echo "openchatgis at http://localhost:8012"
cd backend
exec "${ROOT}/.venv/bin/python" -m uvicorn config.asgi:application \
  --host 127.0.0.1 \
  --port 8012 \
  --timeout-keep-alive 120
