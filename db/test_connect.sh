#!/usr/bin/env bash
# Tests connect.sh on a PostgreSQL server that lives only inside this container.
#   docker compose run --rm --build test-connect
set -uo pipefail
export PATH="$PATH:/usr/lib/postgresql/17/bin"
export PGDATA=/tmp/pg
cd /opt/setup
failed=0
check() { # check "what" "text that must be there" "$output"
  if grep -qF -- "$2" <<<"$3"; then echo "ok    $1"; else echo "FAIL  $1: no '$2' in:"; echo "$3"; failed=1; fi
}
sql() { psql -qAt -h /tmp -U postgres -d "${2:-shop}" -c "$1"; }
start() { pg_ctl -s -w -o "-k /tmp -p 5432 $1" -l /tmp/log start; }

initdb -U postgres --auth-local=trust --auth-host=scram-sha-256 >/dev/null
openssl req -new -x509 -days 2 -nodes -subj /CN=elsewhere -keyout $PGDATA/server.key \
  -out $PGDATA/server.crt 2>/dev/null
chmod 600 $PGDATA/server.key
echo "log_statement = 'all'" >> $PGDATA/postgresql.conf
start "-c shared_preload_libraries=pg_stat_statements -c ssl=on"

# An administrator as on Amazon RDS: may make logins, but is no superuser. "app_owner" is an
# ordinary role that owns one table; the other one belongs to the administrator.
psql -q -h /tmp -U postgres -d postgres <<'SQL'
CREATE ROLE rds_superuser NOLOGIN;
CREATE ROLE master LOGIN CREATEDB CREATEROLE PASSWORD 'admin-secret';
GRANT rds_superuser TO master;
CREATE ROLE clerk LOGIN PASSWORD 'clerk-secret';
GRANT pg_monitor TO master WITH ADMIN OPTION;
CREATE DATABASE shop OWNER master;
\c shop
CREATE EXTENSION pg_stat_statements;
SET ROLE master;
CREATE TABLE orders (id int);
CREATE ROLE app_owner NOLOGIN;
GRANT app_owner TO master;
GRANT CREATE ON SCHEMA public TO app_owner;
CREATE TABLE items (id int);
ALTER TABLE items OWNER TO app_owner;
RESET ROLE;
CREATE ROLE stranger NOLOGIN;  -- the administrator has no rights on this one's table
CREATE TABLE secrets (id int);
ALTER TABLE secrets OWNER TO stranger;
SQL

export DB_CRM_HOST=127.0.0.1 DB_CRM_DATABASE=shop DB_CRM_SSLMODE=require
export DB_CRM_PASSWORD=monitor-secret DB_CRM_READER_PASSWORD=reader-secret
export DB_CRM_CHANGE_PASSWORD=change-secret
connect() { printf '%s\n' "$@" | bash connect.sh crm 2>&1; }

out="$(connect master admin-secret yes)"
check "a non-superuser can finish" "Done." "$out"
check "a refused step is explained" "Skipped: questions asked on the page Ask your data" "$out"
check "an administrator's rights are not given away" "the tables of master belong to an administrator" "$out"
check "the index right is explained before the question" "an owner can also change and delete rows" "$out"
for role in monitor reader change; do
  got="$(PGPASSWORD=$role-secret psql -qAt -h 127.0.0.1 -U querymind_$role -d shop -c "SELECT 'in'" 2>&1)"
  check "querymind_$role can sign in" "in" "$got"
done
check "one refused table does not block the others" "t|t|t|f" \
  "$(sql "SELECT has_table_privilege('querymind_monitor','orders','SELECT'),
          has_table_privilege('querymind_reader','items','SELECT'),
          has_table_privilege('querymind_change','orders','MAINTAIN'),
          has_table_privilege('querymind_monitor','secrets','SELECT')")"
check "the refused table is named" "(1 of the tables: secrets)" "$out"
check "it got the ordinary owner's rights" "t|f" \
  "$(sql "SELECT pg_has_role('querymind_change','app_owner','USAGE'), pg_has_role('querymind_change','master','MEMBER')")"
if grep -qE "(monitor|reader|change|admin)-secret" <<<"$out"; then echo "FAIL  a password was printed"; failed=1
else echo "ok    no password in the output"; fi
if grep -E "(monitor|reader|change)-secret" /tmp/log >/dev/null ||
   [ "$(sql "SELECT count(*) FROM pg_stat_statements WHERE query ~ '(monitor|reader|change)-secret'")" != 0 ]
then echo "FAIL  the server kept a password"; failed=1
else echo "ok    no password in the server's log or statistics"; fi

check "it can be run again" "Done." "$(connect master admin-secret no)"
unset DB_CRM_READER_PASSWORD DB_CRM_CHANGE_PASSWORD
sql "DROP OWNED BY querymind_reader, querymind_change; DROP ROLE querymind_reader, querymind_change"
check "the monitoring login alone is enough" "Done." "$(connect master admin-secret)"
check "and no other login is made" "0" \
  "$(sql "SELECT count(*) FROM pg_roles WHERE rolname IN ('querymind_reader','querymind_change')")"

out="$(connect master not-the-password)"
check "wrong password" "wrong login name or password" "$out"
check "address not found" "address was not found" "$(DB_CRM_HOST=nowhere.invalid connect master x)"
check "no answer" "no answer" "$(DB_CRM_PORT=1 connect master x)"
check "certificate" "certificate could not be checked" "$(DB_CRM_SSLMODE=verify-full connect master admin-secret)"
check "wrong database" "no database with this name" "$(DB_CRM_DATABASE=nothing connect master admin-secret)"
check "an ordinary login cannot do it" "may not create or change the logins" \
  "$(connect querymind_monitor monitor-secret)"
check "nor can one that may write" "may not create or change the logins" \
  "$(connect clerk clerk-secret)"
check "missing setting" "DB_CRM_PASSWORD is empty" "$(DB_CRM_PASSWORD= connect master x)"

pg_ctl -s -w stop; start "-c ssl=on"  # without the statistics library
check "missing extension" "Missing extension: pg_stat_statements" "$(connect master admin-secret)"
pg_ctl -s -w stop
[ $failed = 0 ] && echo "All connect tests passed"
exit $failed
