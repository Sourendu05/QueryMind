#!/usr/bin/env bash
# The made-up warehouse database on Amazon RDS. db/aws-warehouse.ps1 calls this and hands
# over the administrator's name and password in PGUSER and PGPASSWORD.
#   warehouse.sh setup                        tables, logins and the slow query (safe to repeat)
#   warehouse.sh slow|stale|dead|clean        plant a problem for the agent to find
#   warehouse.sh traffic [seconds]            run the slow query once a second
set -euo pipefail
cd "$(dirname "$0")"
stop() { echo "Stopped: $*" >&2; exit 1; }
. ./scramble.sh

: "${DB_WAREHOUSE_HOST:?is empty in .env}" "${PGUSER:?is missing}" "${PGPASSWORD:?is missing}"
export PGHOST="$DB_WAREHOUSE_HOST" PGPORT="${DB_WAREHOUSE_PORT:-5432}"
export PGDATABASE="${DB_WAREHOUSE_DATABASE:-warehouse}" PGCONNECT_TIMEOUT=10
export PGSSLMODE="${DB_WAREHOUSE_SSLMODE:-verify-full}" PGSSLROOTCERT=/opt/certs/rds-global-bundle.pem
run() { psql -q -v ON_ERROR_STOP=1 "$@"; }
listing="SELECT id, title, stock FROM products WHERE supplier_id = 42 ORDER BY title"

case "${1:-setup}" in
  setup)
    # All or nothing: a run that stops halfway leaves no tables with the wrong owner.
    if [ "$(run -Atc "SELECT to_regclass('products') IS NOT NULL")" != t ]; then
      run --single-transaction -f warehouse.sql
      run -c "VACUUM ANALYZE suppliers, products"
    fi
    # connect.sh asks for these three; printf is built in, so no process list shows them.
    printf '%s\n%s\nyes\n' "$PGUSER" "$PGPASSWORD" | bash connect.sh warehouse
    APP_PASSWORD="$(scramble "${APP_PASSWORD:?is empty in .env}")" || exit 1
    export APP_PASSWORD
    run -f traffic.sql
    # Run the slow query a few times, so there is something to investigate.
    for _ in $(seq 30); do echo "$listing;"; done | run >/dev/null ;;
  slow)   # remove the agent's indexes, so that listing one supplier's products is slow again
    run <<'SQL' ;;
SELECT format('DROP INDEX %I.%I', schemaname, indexname) FROM pg_indexes
 WHERE tablename = 'products' AND indexname LIKE 'qm\_idx\_products\_%' \gexec
SQL
  stale)  # half as many rows again, and nobody refreshes the statistics
    run -c "ALTER TABLE suppliers SET (autovacuum_enabled = false)" \
        -c "INSERT INTO suppliers SELECT g, 'Supplier ' || g, 'Kenya'
            FROM generate_series((SELECT max(id) + 1 FROM suppliers),
                                 (SELECT max(id) + count(*) / 2 FROM suppliers)) g" ;;
  dead)   # many dead rows and nobody cleans up
    run -c "ALTER TABLE products SET (autovacuum_enabled = false)" \
        -c "UPDATE products SET stock = stock + 1 WHERE id <= 250000" ;;
  traffic)
    for _ in $(seq "${2:-120}"); do run -c "$listing" >/dev/null; sleep 1; done ;;
  clean)
    run -c "ALTER TABLE products RESET (autovacuum_enabled)" \
        -c "ALTER TABLE suppliers RESET (autovacuum_enabled)" ;;
  *) stop "use setup, slow, stale, dead, traffic or clean" ;;
esac
echo "done: ${1:-setup}"
