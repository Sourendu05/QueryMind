#!/bin/sh
# Never start with Grafana's well-known default password.
if [ -z "$GRAFANA_PASSWORD" ]; then
  echo "GRAFANA_PASSWORD is empty: add it to .env (see README)" >&2
  exit 1
fi
export GF_SECURITY_ADMIN_PASSWORD="$GRAFANA_PASSWORD"
exec /run.sh
