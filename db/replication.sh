#!/usr/bin/env bash
# Lets a standby copy this server. Erases nothing and is safe to run again.
set -euo pipefail

if [ -z "${REPLICATION_PASSWORD:-}" ]; then
  echo "REPLICATION_PASSWORD is empty, so no standby can connect (see README)"
  exit 0
fi

# A role that may copy the server and has no rights on any table.
psql -q -v ON_ERROR_STOP=1 -U postgres -d postgres -v pw="$REPLICATION_PASSWORD" <<'SQL'
SELECT 'CREATE ROLE sp08_replica LOGIN REPLICATION'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sp08_replica') \gexec
SET pg_stat_statements.track_utility = off;  -- it would keep the password's text
ALTER ROLE sp08_replica PASSWORD :'pw';
SQL

# pg_hba.conf says who may connect. The first matching line wins.
hba="$PGDATA/pg_hba.conf"
if ! grep -q sp08_replica "$hba"; then
  # Allow copying from this Docker network, and refuse ordinary sessions for this role.
  new="host replication sp08_replica samenet scram-sha-256
host all sp08_replica all reject
$(cat "$hba")"
  echo "$new" > "$hba"   # writing into the file keeps its owner and permissions
fi
psql -q -U postgres -d postgres -c "SELECT pg_reload_conf()" > /dev/null
echo "Replication ready"
