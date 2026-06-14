#!/usr/bin/env bash
# Launch the STELLA server: load .env, then run via the project venv.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Export everything defined in .env (if present)
if [ -f "$DIR/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$DIR/.env"
  set +a
fi

exec "$DIR/.venv/bin/python" "$DIR/server/app.py"
