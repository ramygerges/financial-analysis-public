#!/bin/sh
# Start the demo app: wait for MySQL, create or update its tables, fill an
# empty database with the demo data, then serve.
#
# Safe to run on every start. `migrate` applies only what the database has not
# had, and the seed does nothing once there are companies in it - so a restart
# keeps whatever was changed in the app, and `docker compose down -v` (which
# deletes the database's volume) is what puts the demo back as it was.
set -e

echo "Waiting for the database..."
python - <<'EOF'
import time

import sqlalchemy as sa

from app.db.engine import get_engine

for _ in range(90):
    try:
        with get_engine().connect() as conn:
            conn.execute(sa.text("SELECT 1"))
        break
    except Exception:
        time.sleep(2)
else:
    raise SystemExit("The database did not come up within three minutes.")
EOF

python -m app.cli migrate
python -m app.demo_seed

# Railway names the public domain it serves the app at; Docker Compose has none.
if [ -n "$RAILWAY_PUBLIC_DOMAIN" ]; then
  echo "Financial Analysis demo: open https://$RAILWAY_PUBLIC_DOMAIN/start"
else
  echo "Financial Analysis demo: open http://localhost:${DEMO_PORT:-8080}"
fi
# PORT is what hosting platforms tell an app to listen on; 8000 in Docker
# Compose. The proxy headers give the public demo's rate limit each visitor's
# own address rather than the platform's proxy's.
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-*}"
