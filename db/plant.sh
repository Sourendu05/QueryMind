#!/usr/bin/env bash
# Plant a problem in the made-up inventory database, for the agent to find and fix.
#   docker compose exec inventory bash /opt/setup/plant.sh slow|stale|dead|broken|traffic|clean
set -euo pipefail
run() { psql -q -v ON_ERROR_STOP=1 -U postgres -d inventory "$@"; }
listing="SELECT id, title, stock FROM products WHERE supplier_id = 42 ORDER BY title"

case "${1:-}" in
  slow)     # remove the agent's index, so that listing one supplier's products is slow again
    run -c "DROP INDEX IF EXISTS qm_idx_products_supplier_id, qm_idx_products_supplier_id_title" ;;
  stale)    # many changed rows and nobody refreshes the statistics (few of them are dead)
    run -c "ALTER TABLE suppliers SET (autovacuum_enabled = false)" \
        -c "INSERT INTO suppliers SELECT g, 'Supplier ' || g, 'Kenya'
            FROM generate_series((SELECT max(id) + 1 FROM suppliers),
                                 (SELECT max(id) + 1500 FROM suppliers)) g" ;;
  dead)     # many dead rows and nobody cleans up
    run -c "ALTER TABLE products SET (autovacuum_enabled = false)" \
        -c "UPDATE products SET stock = stock + 1 WHERE id <= 250000" ;;
  broken)   # an index marked as broken, as if building it had been interrupted
    run -c "CREATE INDEX IF NOT EXISTS products_title ON products (title)" \
        -c "UPDATE pg_index SET indisvalid = false
            WHERE indexrelid = 'products_title'::regclass" ;;
  traffic)  # the application at work: the same listing, once a second for a while
    for _ in $(seq "${2:-120}"); do run -c "$listing" > /dev/null; sleep 1; done ;;
  clean)
    run -c "ALTER TABLE products RESET (autovacuum_enabled)" \
        -c "ALTER TABLE suppliers RESET (autovacuum_enabled)" \
        -c "DROP INDEX IF EXISTS products_title" ;;
  *) echo "usage: plant.sh slow|stale|dead|broken|traffic [seconds]|clean" >&2; exit 1 ;;
esac
echo "done: $*"
