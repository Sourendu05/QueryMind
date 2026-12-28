#!/usr/bin/env bash
# Proves a backup of shopdb can be restored. It never changes shopdb.
#   docker compose exec db bash /opt/setup/backup_drill.sh
set -euo pipefail

copy=shopdb_restore
dump=$(mktemp)
now() { date +%s%3N; }   # milliseconds
seconds() { awk -v ms="$(($2 - $1))" 'BEGIN { printf "%.1f", ms / 1000 }'; }
count() { psql -U postgres -d "$1" -tAc "SELECT count(*) FROM $2"; }

trap 'rm -f "$dump"' EXIT
start=$(now)
pg_dump -U postgres -d shopdb -Fc -f "$dump"
dumped=$(now)

# This fails if the copy already exists, so only a database made here is ever removed.
createdb -U postgres "$copy"
trap 'rm -f "$dump"; dropdb -U postgres "$copy"; echo "Removed $copy"' EXIT
pg_restore -U postgres -d "$copy" --exit-on-error "$dump"
restored=$(now)

tables=$(psql -U postgres -d shopdb -tAc \
  "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables
    WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1")
[ -n "$tables" ] || { echo "shopdb has no tables to compare" >&2; exit 1; }

result=0
for table in $tables; do
  original=$(count shopdb "$table")
  restored_rows=$(count "$copy" "$table")
  verdict=same
  [ "$original" = "$restored_rows" ] || { verdict=DIFFERENT; result=1; }
  echo "$table: shopdb $original, $copy $restored_rows -> $verdict"
done

echo "Backup took $(seconds "$start" "$dumped")s, restore $(seconds "$dumped" "$restored")s," \
     "total with checks $(seconds "$start" "$(now)")s"
[ "$result" = 0 ] && echo "Drill passed" || echo "Drill FAILED" >&2
exit "$result"
