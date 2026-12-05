#!/bin/sh
# entrypoint.sh — wait for PostgreSQL, run migrations, start uvicorn.
set -e

echo "⏳  Waiting for PostgreSQL at ${POSTGRES_HOST:-db}:${POSTGRES_PORT:-5432}…"

# Poll until the DB accepts connections (max 60 s)
MAX_TRIES=30
COUNT=0
until python -c "
import sys, psycopg2, os
try:
    psycopg2.connect(
        host=os.environ.get('POSTGRES_HOST', 'db'),
        port=int(os.environ.get('POSTGRES_PORT', 5432)),
        dbname=os.environ.get('POSTGRES_DB', 'opscopilot'),
        user=os.environ.get('POSTGRES_USER', 'opscopilot'),
        password=os.environ.get('POSTGRES_PASSWORD', 'opscopilot'),
    ).close()
    sys.exit(0)
except Exception:
    sys.exit(1)
"; do
    COUNT=$((COUNT + 1))
    if [ "$COUNT" -ge "$MAX_TRIES" ]; then
        echo "❌  PostgreSQL did not become ready in time. Exiting."
        exit 1
    fi
    echo "   … not ready yet (attempt $COUNT/$MAX_TRIES), retrying in 2 s"
    sleep 2
done

echo "✅  PostgreSQL is ready."

echo "🔄  Running Alembic migrations…"
alembic upgrade head

echo "🚀  Starting uvicorn…"
exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --workers 1 \
    --log-level info
