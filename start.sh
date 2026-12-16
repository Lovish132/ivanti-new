#!/usr/bin/env bash
# Render start command:  bash start.sh
# Runs the whole demo in ONE web service. Only the console is public (0.0.0.0:$PORT);
# the translation service and Mailpit listen on 127.0.0.1 and are used by the console only.
set -euo pipefail
cd "$(dirname "$0")"

CONSOLE_PORT="${PORT:-8090}"
TS_PORT="${TS_PORT:-8080}"
MAILPIT_BIN="${MAILPIT_BIN:-$PWD/bin/mailpit}"
MAILPIT_WEB_PORT="${MAILPIT_WEB_PORT:-8025}"

# Internal wiring (same role as docker-compose.yml). Values set in the dashboard win.
export WSC_BASE_URL_DEV="${WSC_BASE_URL_DEV:-http://127.0.0.1:${TS_PORT}}"
export IVANTI_BASE_URL_DEV="${IVANTI_BASE_URL_DEV:-http://127.0.0.1:${CONSOLE_PORT}}"
export SMTP_HOST="${SMTP_HOST:-127.0.0.1}"
export SMTP_PORT="${SMTP_PORT:-1025}"
export MAILPIT_WEB_URL="${MAILPIT_WEB_URL:-}"   # not reachable from outside: hides the header link

# The console calls the two APIs with the first key each of them accepts.
if [ -n "${TS_API_KEYS:-}" ]; then export WSC_API_KEY_DEV="${WSC_API_KEY_DEV:-${TS_API_KEYS%%,*}}"; fi
if [ -n "${MOCK_IVANTI_API_KEYS:-}" ]; then export IVANTI_API_KEY_DEV="${IVANTI_API_KEY_DEV:-${MOCK_IVANTI_API_KEYS%%,*}}"; fi

trap 'kill $(jobs -p) 2>/dev/null || true' EXIT
trap 'exit 0' TERM INT

"$MAILPIT_BIN" --smtp "127.0.0.1:${SMTP_PORT}" --listen "127.0.0.1:${MAILPIT_WEB_PORT}" \
  --max 200 --disable-version-check --quiet &
(cd translation-service && exec python -m uvicorn app.main:app --host 127.0.0.1 --port "$TS_PORT" --no-access-log) &
(cd mock-ivanti && exec python -m uvicorn app.main:app --host 0.0.0.0 --port "$CONSOLE_PORT") &

# If any process stops, stop the service so Render restarts it.
wait -n
exit 1
