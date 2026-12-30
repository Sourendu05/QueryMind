#!/usr/bin/env bash
# A read-only copy of db. First start: copy the whole server. Later: just start.
set -euo pipefail

if [ -z "${REPLICATION_PASSWORD:-}" ]; then
  echo "REPLICATION_PASSWORD is empty: add it to .env (see README)" >&2
  exit 1
fi

# standby.signal is written only when a copy finishes, so a half-done copy is redone.
if [ ! -f "$PGDATA/standby.signal" ]; then
  find "$PGDATA" -mindepth 1 -delete   # this container's own volume, never db's
  chown postgres:postgres "$PGDATA"
  PGPASSWORD="$REPLICATION_PASSWORD" gosu postgres \
    pg_basebackup -h db -U sp08_replica -D "$PGDATA" -R -X stream -c fast
fi
chmod 700 "$PGDATA"

# cluster_name is the name the primary shows for this standby.
exec docker-entrypoint.sh postgres -c shared_preload_libraries=pg_stat_statements \
  -c track_io_timing=on -c cluster_name=standby
