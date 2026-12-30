-- Prepare any PostgreSQL database for QueryMind to look at. An administrator of THAT
-- database runs this once, in that database. It changes no data and erases nothing.
-- The easy way, which also hides the passwords:  docker compose run --rm --build connect crm
-- By hand:
--   psql "host=... dbname=... user=..." -v monitor_pw='a long password' -f other_database.sql
\set ON_ERROR_STOP on

-- connect.sh hands the values over in the environment: a process list shows arguments.
\if :{?monitor_pw}
\else
\getenv monitor_pw QM_MONITOR_PW
\getenv reader_pw QM_READER_PW
\getenv change_pw QM_CHANGE_PW
\getenv allow_indexes QM_ALLOW_INDEXES
\endif

-- The administrator of a hosted database is not a real superuser and may be refused some
-- steps. Those are skipped, and one line says what will not work.
CREATE OR REPLACE FUNCTION pg_temp.optional(command text, missing text) RETURNS text
LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE command;
  RETURN NULL;
EXCEPTION WHEN insufficient_privilege OR undefined_file OR undefined_object
               OR feature_not_supported OR object_not_in_prerequisite_state THEN
  RETURN 'Skipped: ' || missing;
END $$;

-- One table at a time: GRANT ... ON ALL TABLES gives nothing at all when one is refused.
CREATE OR REPLACE FUNCTION pg_temp.on_tables(wanted text, login text, kinds text, missing text)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  item regclass;
  refused text[] := '{}';
BEGIN
  FOR item IN SELECT oid FROM pg_class WHERE relnamespace = 'public'::regnamespace
                 AND relkind::text = ANY (string_to_array(kinds, NULL)) ORDER BY relname LOOP
    BEGIN
      EXECUTE format('GRANT %s ON %s TO %I', wanted, item, login);
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    -- Without the right to pass it on, GRANT only warns. So look at the result.
    IF NOT has_table_privilege(login, item, wanted) THEN refused := refused || item::text; END IF;
  END LOOP;
  IF refused = '{}' THEN RETURN NULL; END IF;
  RETURN format('Skipped: %s (%s of the tables: %s%s)', missing, cardinality(refused),
                array_to_string(refused[1:5], ', '),
                CASE WHEN cardinality(refused) > 5 THEN ', ...' ELSE '' END);
END $$;
\pset tuples_only on

SELECT rolsuper AS admin FROM pg_roles WHERE rolname = current_user \gset
\if :admin
-- Otherwise the statistics would keep the text of ALTER ROLE, with the password in it.
SELECT pg_temp.optional('SET pg_stat_statements.track_utility = off', NULL);
\endif

-- Slow-query statistics. The server must also have pg_stat_statements in
-- shared_preload_libraries; most hosted databases already do.
SELECT pg_temp.optional('CREATE EXTENSION IF NOT EXISTS pg_stat_statements',
  'the extension pg_stat_statements could not be added, so slow queries cannot be found.');

-- Index dry runs. Optional: without it everything else still works.
SELECT pg_temp.optional('CREATE EXTENSION IF NOT EXISTS hypopg',
  'the extension hypopg could not be added, so an index cannot be tested before it is built.');

-- One login that may look, and nothing else. CONNECTION LIMIT protects the server.
SELECT 'CREATE ROLE querymind_monitor LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'querymind_monitor') \gexec
ALTER ROLE querymind_monitor PASSWORD :'monitor_pw' CONNECTION LIMIT 10;
ALTER ROLE querymind_monitor SET default_transaction_read_only = on;
SELECT pg_temp.optional('GRANT pg_monitor TO querymind_monitor',
  'the right pg_monitor could not be given, so the agent cannot see the queries and locks of '
  'other logins, or disk latency.');
-- Showing a plan needs the right to read the tables. The tools never return their rows.
GRANT USAGE ON SCHEMA public TO querymind_monitor;
SELECT pg_temp.on_tables('SELECT', 'querymind_monitor', 'rpvmf',
  'reading could not be allowed everywhere, so some queries cannot be explained');

-- Optional login for the web page's SQL box, only when -v reader_pw=... is given.
-- It cannot see other sessions or stored queries.
\if :{?reader_pw}
SELECT 'CREATE ROLE querymind_reader LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'querymind_reader') \gexec
ALTER ROLE querymind_reader PASSWORD :'reader_pw' CONNECTION LIMIT 3;
ALTER ROLE querymind_reader SET default_transaction_read_only = on;
SELECT pg_temp.optional(
  'ALTER ROLE querymind_reader SET pg_stat_statements.track = ''none''',
  'questions asked on the page Ask your data will also appear in the slow-query statistics.');
GRANT USAGE ON SCHEMA public TO querymind_reader;
SELECT pg_temp.on_tables('SELECT', 'querymind_reader', 'rpvmf',
  'reading could not be allowed everywhere, so some questions about the data will fail');
\endif

-- Optional login for fixes, only when -v change_pw=... is given. Without it the agent only
-- looks and advises. On PostgreSQL 17 or newer it may refresh statistics, clean up dead
-- rows and rebuild indexes, and cannot read, change or delete a row.
\if :{?change_pw}
SELECT 'CREATE ROLE querymind_change LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'querymind_change') \gexec
ALTER ROLE querymind_change PASSWORD :'change_pw' CONNECTION LIMIT 3;
GRANT USAGE ON SCHEMA public TO querymind_change;
SELECT pg_temp.on_tables('MAINTAIN', 'querymind_change', 'rpm',
  'maintenance could not be allowed everywhere, so the agent only advises there')
 WHERE current_setting('server_version_num')::int >= 170000;

-- Creating an index needs the rights of the table's OWNER (before version 17 every fix
-- does). An owner can also change and delete rows. The app only runs its four fixed
-- statements, but the database itself would not stop anything else. So this is a separate
-- choice: -v allow_indexes=yes. Tables that belong to an administrator are left out: their
-- owner's rights would reach far beyond the tables.
\if :{?allow_indexes}
\else
\set allow_indexes no
\endif
\if :allow_indexes
SELECT pg_temp.optional('GRANT CREATE ON SCHEMA public TO querymind_change',
  'creating an index could not be allowed, so the agent only advises on indexes.');
SELECT CASE
  WHEN r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls
       OR EXISTS (SELECT FROM pg_roles a WHERE a.rolname = 'rds_superuser'
                  AND pg_has_role(r.oid, a.oid, 'MEMBER'))
  THEN format('Skipped: the tables of %I belong to an administrator, whose rights are not '
              'given away. The agent only advises on indexes there. To change that, give the '
              'tables an owner that is an ordinary role.', r.rolname)
  ELSE pg_temp.optional(
    format('GRANT %I TO querymind_change%s', r.rolname,
           CASE WHEN current_setting('server_version_num')::int >= 160000
                THEN ' WITH INHERIT TRUE, SET FALSE' ELSE '' END),
    format('the rights of %I could not be given, so the agent only advises on indexes of its '
           'tables.', r.rolname)) END
  FROM (SELECT DISTINCT relowner FROM pg_class
         WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace) t
  JOIN pg_roles r ON r.oid = t.relowner
 WHERE r.rolname <> 'querymind_change';

-- A second lock on the door: this login may not DROP anything. Only a superuser can add it.
\if :admin
CREATE OR REPLACE FUNCTION querymind_no_drop() RETURNS event_trigger LANGUAGE plpgsql AS $$
BEGIN
  IF session_user = 'querymind_change' THEN
    RAISE EXCEPTION 'DROP is blocked for this login';
  END IF;
END $$;
DROP EVENT TRIGGER IF EXISTS querymind_no_drop;
CREATE EVENT TRIGGER querymind_no_drop ON sql_drop
  WHEN TAG IN ('DROP TABLE', 'DROP INDEX', 'DROP SCHEMA', 'DROP OWNED', 'ALTER TABLE')
  EXECUTE FUNCTION querymind_no_drop();
\else
SELECT 'Skipped: the extra block against DROP needs a superuser. The app still never runs DROP.';
\endif
\endif
\endif
\pset tuples_only off
