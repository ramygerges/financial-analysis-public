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
python scripts/seed_demo.py

echo "Financial Analysis demo: open http://localhost:${DEMO_PORT:-8080}"
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
