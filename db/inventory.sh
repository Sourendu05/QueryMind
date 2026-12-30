#!/usr/bin/env bash
# A small second server with different tables, to show that the agent is not tied to shopdb.
# PostgreSQL's own start script runs everything in this folder once, on an empty volume.
set -euo pipefail
cp /opt/setup/inventory.sql /docker-entrypoint-initdb.d/

# In the background: as soon as the server answers, give the warehouse application its login.
# Over the network it only answers when the first start is completely done.
(
  until pg_isready -q -h 127.0.0.1 -U postgres; do sleep 1; done
  psql -q -U postgres -d inventory -f /opt/setup/traffic.sql
) &

exec docker-entrypoint.sh postgres -c shared_preload_libraries=pg_stat_statements \
  -c track_io_timing=on
