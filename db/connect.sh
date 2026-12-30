#!/usr/bin/env bash
# Prepare another PostgreSQL database for QueryMind. First list it in .env, then run
#   docker compose run --rm --build connect crm
# It asks for that database's administrator, and saves neither the name nor the password.
# Passwords never go on a command line, where a process list would show them, and never to
# the server as readable text, where its statistics or log could keep them.
set -uo pipefail
cd "$(dirname "$0")"

stop() { echo "Stopped: $*" >&2; exit 1; }

name="${1:-}"
[[ "$name" =~ ^[a-z][a-z0-9_]{0,30}$ ]] || stop "give the name from OTHER_DATABASES, for example: connect crm"
setting() { local key="DB_${name^^}_$1"; printf '%s' "${!key:-${2:-}}"; }

for key in HOST DATABASE PASSWORD; do
  [ -n "$(setting $key)" ] || stop "DB_${name^^}_$key is empty in .env"
done
for role in "" READER_ CHANGE_; do
  user="$(setting "${role}USER")"
  kind="${role%_}"; kind="${kind,,}"
  [ -z "$user" ] || [ "$user" = "querymind_${kind:-monitor}" ] ||
    stop "this only makes the logins querymind_...; remove DB_${name^^}_${role}USER from .env"
done

# What the client says when it cannot connect, in the words of app/db.py.
explain() {
  case "$1" in
    *"could not translate host name"*) echo "the address was not found; check the host name" ;;
    *"password authentication failed"*|*"no password supplied"*) echo "wrong login name or password" ;;
    *"no pg_hba.conf entry"*) echo "the server does not accept this login from this address" ;;
    *certificate*|*"does not support SSL"*)
      echo "the server's certificate could not be checked, or it offers no encryption" ;;
    *database*"does not exist"*) echo "there is no database with this name" ;;
    *"timeout expired"*|*"Connection refused"*|*"No route to host"*|*unreachable*)
      echo "no answer; the server is off, or a firewall does not let this computer in" ;;
    *) echo "unknown reason" ;;
  esac
}

# SCRAM-SHA-256, the form in which PostgreSQL itself stores a password.
scramble() {
  PLAIN="$1" perl -MDigest::SHA=hmac_sha256,sha256 -MMIME::Base64 -e '
    my $plain = $ENV{PLAIN};
    die if $plain =~ /[^\x21-\x7e]/;
    open(my $random, "<:raw", "/dev/urandom") or die; read($random, my $salt, 16) == 16 or die;
    my $block = my $sum = hmac_sha256($salt . pack("N", 1), $plain);
    for (2 .. 4096) { $block = hmac_sha256($block, $plain); $sum ^= $block; }
    print "SCRAM-SHA-256\$4096:", encode_base64($salt, ""), "\$",
      encode_base64(sha256(hmac_sha256("Client Key", $sum)), ""), ":",
      encode_base64(hmac_sha256("Server Key", $sum), "");' 2>/dev/null ||
    stop "a password in .env has a space or a special letter; use letters, digits and signs"
}

export PGHOST="$(setting HOST)" PGPORT="$(setting PORT 5432)" PGDATABASE="$(setting DATABASE)"
export PGSSLMODE="$(setting SSLMODE verify-full)" PGCONNECT_TIMEOUT=10
bundle=/etc/ssl/certs/ca-certificates.crt
[[ "${PGHOST,,}" == *.rds.amazonaws.com ]] && bundle=/opt/certs/rds-global-bundle.pem
[[ "$PGSSLMODE" == verify* ]] && export PGSSLROOTCERT="$(setting SSLROOTCERT "$bundle")"

echo "Preparing the database $PGDATABASE for QueryMind, under the name $name."
read -rp "Administrator's login name: " PGUSER
read -rsp "Administrator's password (it stays invisible): " PGPASSWORD
echo
export PGUSER PGPASSWORD
problem="$(psql -qAtc "SELECT 1" 2>&1 >/dev/null)" || stop "cannot connect: $(explain "$problem")"

export QM_MONITOR_PW QM_READER_PW QM_CHANGE_PW QM_ALLOW_INDEXES
QM_MONITOR_PW="$(scramble "$(setting PASSWORD)")" || exit 1
unset QM_READER_PW QM_CHANGE_PW QM_ALLOW_INDEXES
if [ -n "$(setting READER_PASSWORD)" ]; then
  QM_READER_PW="$(scramble "$(setting READER_PASSWORD)")" || exit 1; export QM_READER_PW
fi
if [ -n "$(setting CHANGE_PASSWORD)" ]; then
  QM_CHANGE_PW="$(scramble "$(setting CHANGE_PASSWORD)")" || exit 1; export QM_CHANGE_PW
  cat <<'TEXT'

May the agent create indexes here, after a person approves?
PostgreSQL has no separate right for that: the login querymind_change would get the rights of
the tables' owner, and an owner can also change and delete rows. The app itself only runs its
four fixed statements, but the database would not stop anything else. With "no" the agent
still finds missing indexes and tells you the command.
TEXT
  read -rp "Allow it? Type yes or no: " answer
  if [ "${answer,,}" = yes ]; then export QM_ALLOW_INDEXES=yes; fi
fi

# Only our own lines are shown: a message from the server could repeat a statement.
errors="$(mktemp)"
notes="$(psql -qAt -v VERBOSITY=sqlstate -f other_database.sql 2>"$errors")"; result=$?
echo
grep -E '^Skipped:' <<<"$notes"
if [ $result -ne 0 ]; then
  code="$(grep -oE 'ERROR: +[0-9A-Z]{5}' "$errors" | grep -oE '[0-9A-Z]{5}$' | head -1)"
  if [ "$code" = 42501 ] || [ "$code" = 25006 ]; then  # no right, or a read-only login
    stop "this administrator may not create or change the logins. Nothing in your data was changed"
  fi
  stop "an unexpected step failed (PostgreSQL error ${code:-unknown}). Nothing in your data was changed"
fi

# Prove it with the new login, the way the app will use it.
export PGUSER=querymind_monitor PGPASSWORD="$(setting PASSWORD)"
problem="$(psql -qAtc "SELECT 1" 2>&1 >/dev/null)" ||
  stop "the logins are made, but querymind_monitor cannot connect: $(explain "$problem")"
if ! psql -qAtc "SELECT count(*) FROM pg_stat_statements" >/dev/null 2>&1; then
  echo "Missing extension: pg_stat_statements is not active, so slow queries cannot be found."
  echo "Add it to shared_preload_libraries on that server and restart it (see README)."
fi
echo "Done. Now press \"Check again\" on the Databases page."
