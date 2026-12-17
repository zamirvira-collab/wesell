#!/usr/bin/env bash
# Isolated local PostgreSQL cluster; never uses the production DATABASE_URL.
set -euo pipefail
cd "$(dirname "$0")/.."
if ! command -v initdb >/dev/null; then
    if command -v brew >/dev/null && brew list --versions postgresql@16 >/dev/null 2>&1; then
        export PATH="$(brew --prefix postgresql@16)/bin:$PATH"
    else
        echo "PostgreSQL 16 is required. On macOS: brew install postgresql@16" >&2
        exit 1
    fi
fi
python -c 'import psycopg2'
work="$(mktemp -d /tmp/wesell-pg.XXXXXXXX)"
cleanup() {
    pg_ctl -D "$work/data" -m fast -w stop >/dev/null 2>&1 || true
    rm -rf -- "$work"
}
trap cleanup EXIT
initdb -D "$work/data" -A trust --no-locale -E UTF8 >/dev/null
pg_ctl -D "$work/data" -l "$work/server.log" -o "-h '' -k $work -p 55437" -w start
createdb -h "$work" -p 55437 wesell_staff_test
WESELL_TEST_PG_SOCKET="$work" WESELL_TEST_PG_PORT=55437 python -m unittest discover -s tests -p test_staff_portal.py -v
WESELL_TEST_PG_SOCKET="$work" WESELL_TEST_PG_PORT=55437 python -m unittest discover -s tests -p test_hr.py -v
echo "PostgreSQL staff portal and HR verification passed."
