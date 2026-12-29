#!/usr/bin/env bash
set -euo pipefail
cd /opt/setup
run() { psql -q -v ON_ERROR_STOP=1 -U postgres -d "$1" "${@:2}"; }
run postgres -v monitor_pw="$MONITOR_PASSWORD" -v change_pw="$CHANGE_PASSWORD" \
             -v app_pw="$APP_PASSWORD" -v agent_pw="$AGENT_PASSWORD" -f 01_roles.sql
run shopdb -f 02_schema.sql
run shopdb -f 03_seed.sql
run postgres -f 04_guardrails.sql
run shopdb -f agent.sql
run shopdb -v reader_pw="$MONITOR_PASSWORD" -f reader.sql
bash replication.sh
echo "Database ready"
