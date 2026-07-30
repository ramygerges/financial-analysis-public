#!/usr/bin/env bash
# Manage the throwaway local MySQL instance used for development and tests.
#
# This is a disposable database: its own datadir under .devdb/ (gitignored),
# its own port (3307, distinct from MySQL's default 3306), its own two
# databases (financial_analysis_dev for the browser-run app,
# financial_analysis_test for pytest). It never touches real data.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="$ROOT_DIR/.devdb/data"
RUN_DIR="$ROOT_DIR/.devdb/run"
SOCKET="$RUN_DIR/mysqld.sock"
PIDFILE="$RUN_DIR/mysqld.pid"
PORT=3307
MYSQLD="/opt/homebrew/opt/mysql/bin/mysqld"
MYSQL="/opt/homebrew/opt/mysql/bin/mysql"
MYSQLADMIN="/opt/homebrew/opt/mysql/bin/mysqladmin"
BASEDIR="/opt/homebrew/opt/mysql"

cmd="${1:-}"

start() {
  mkdir -p "$RUN_DIR"
  if "$MYSQLADMIN" --socket="$SOCKET" -u root ping >/dev/null 2>&1; then
    echo "devdb already running on port $PORT"
    return 0
  fi
  if [ ! -d "$DATA_DIR/mysql" ]; then
    echo "Initializing fresh datadir at $DATA_DIR ..."
    mkdir -p "$DATA_DIR"
    "$MYSQLD" --initialize-insecure --datadir="$DATA_DIR" --basedir="$BASEDIR"
  fi
  "$MYSQLD" \
    --datadir="$DATA_DIR" \
    --basedir="$BASEDIR" \
    --socket="$SOCKET" \
    --pid-file="$PIDFILE" \
    --port="$PORT" \
    --bind-address=127.0.0.1 \
    --mysqlx=OFF \
    --log-error="$RUN_DIR/error.log" \
    > "$RUN_DIR/stdout.log" 2>&1 &
  disown
  for _ in $(seq 1 30); do
    if "$MYSQLADMIN" --socket="$SOCKET" -u root ping >/dev/null 2>&1; then
      echo "devdb ready on 127.0.0.1:$PORT (socket $SOCKET)"
      "$MYSQL" --socket="$SOCKET" -u root -e "
        CREATE DATABASE IF NOT EXISTS financial_analysis_dev CHARACTER SET utf8mb4;
        CREATE DATABASE IF NOT EXISTS financial_analysis_test CHARACTER SET utf8mb4;
        CREATE USER IF NOT EXISTS 'fadev'@'127.0.0.1' IDENTIFIED BY 'fadev_local_only';
        GRANT ALL PRIVILEGES ON financial_analysis_dev.* TO 'fadev'@'127.0.0.1';
        GRANT ALL PRIVILEGES ON financial_analysis_test.* TO 'fadev'@'127.0.0.1';
        FLUSH PRIVILEGES;"
      return 0
    fi
    sleep 0.5
  done
  echo "devdb did not become ready in time - check $RUN_DIR/error.log" >&2
  exit 1
}

stop() {
  if [ -S "$SOCKET" ] && "$MYSQLADMIN" --socket="$SOCKET" -u root ping >/dev/null 2>&1; then
    "$MYSQLADMIN" --socket="$SOCKET" -u root shutdown
    echo "devdb stopped"
  else
    echo "devdb not running"
  fi
}

status() {
  if [ -S "$SOCKET" ] && "$MYSQLADMIN" --socket="$SOCKET" -u root ping >/dev/null 2>&1; then
    echo "devdb running on 127.0.0.1:$PORT"
  else
    echo "devdb not running"
  fi
}

reset_schema() {
  local db="${2:-financial_analysis_test}"
  echo "Dropping and recreating $db from tests/schema.sql ..."
  "$MYSQL" --socket="$SOCKET" -u root -e "DROP DATABASE IF EXISTS $db; CREATE DATABASE $db CHARACTER SET utf8mb4;"
  "$MYSQL" --socket="$SOCKET" -u root "$db" < "$ROOT_DIR/tests/schema.sql"
  "$MYSQL" --socket="$SOCKET" -u root -e "GRANT ALL PRIVILEGES ON $db.* TO 'fadev'@'127.0.0.1'; FLUSH PRIVILEGES;"
  echo "done"
}

case "$cmd" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  reset-schema) reset_schema "$@" ;;
  *) echo "Usage: $0 {start|stop|status|reset-schema [db_name]}" >&2; exit 1 ;;
esac
