#!/usr/bin/env bash
# A small second server with different tables, to show that the agent is not tied to shopdb.
# PostgreSQL's own start script runs everything in this folder once, on an empty volume.
set -euo pipefail
cp /opt/setup/inventory.sql /docker-entrypoint-initdb.d/
exec docker-entrypoint.sh postgres -c shared_preload_libraries=pg_stat_statements
