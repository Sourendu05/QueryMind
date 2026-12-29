-- Prepare any PostgreSQL database for QueryMind to look at. An administrator of THAT
-- database runs this once, in that database. It changes no data and erases nothing:
--   psql "host=... dbname=... user=..." -v monitor_pw='a long password' -f other_database.sql
\set ON_ERROR_STOP on

-- Slow-query statistics. The server must also have pg_stat_statements in
-- shared_preload_libraries; most hosted databases already do.
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- Index dry runs. Optional: without it everything else still works.
SELECT 'CREATE EXTENSION IF NOT EXISTS hypopg'
 WHERE EXISTS (SELECT FROM pg_available_extensions WHERE name = 'hypopg') \gexec

-- One login that may look, and nothing else. CONNECTION LIMIT protects the server.
SELECT 'CREATE ROLE querymind_monitor LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'querymind_monitor') \gexec
ALTER ROLE querymind_monitor PASSWORD :'monitor_pw' CONNECTION LIMIT 10;
ALTER ROLE querymind_monitor SET default_transaction_read_only = on;
GRANT pg_monitor TO querymind_monitor;
-- Showing a plan needs the right to read the tables. The tools never return their rows.
GRANT USAGE ON SCHEMA public TO querymind_monitor;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO querymind_monitor;

-- Optional login for the web page's SQL box, only when -v reader_pw=... is given.
-- It cannot see other sessions or stored queries.
\if :{?reader_pw}
SELECT 'CREATE ROLE querymind_reader LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'querymind_reader') \gexec
ALTER ROLE querymind_reader PASSWORD :'reader_pw' CONNECTION LIMIT 3;
ALTER ROLE querymind_reader SET default_transaction_read_only = on;
ALTER ROLE querymind_reader SET pg_stat_statements.track = 'none';
GRANT USAGE ON SCHEMA public TO querymind_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO querymind_reader;
\endif

-- Optional login for fixes, only when -v change_pw=... is given. Without it the agent only
-- looks and advises. On PostgreSQL 17 or newer it may refresh statistics, clean up dead
-- rows and rebuild indexes, and cannot read, change or delete a row.
\if :{?change_pw}
SELECT 'CREATE ROLE querymind_change LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'querymind_change') \gexec
ALTER ROLE querymind_change PASSWORD :'change_pw' CONNECTION LIMIT 3;
GRANT USAGE ON SCHEMA public TO querymind_change;
SELECT 'GRANT MAINTAIN ON ALL TABLES IN SCHEMA public TO querymind_change'
 WHERE current_setting('server_version_num')::int >= 170000 \gexec

-- Creating an index needs the rights of the table's OWNER (before version 17 every fix
-- does). An owner can also change and delete rows. The app only runs its four fixed
-- statements, but the database itself would not stop anything else. So this is a separate
-- choice: -v allow_indexes=yes. Tables that belong to a superuser are left out.
\if :{?allow_indexes}
\else
\set allow_indexes no
\endif
\if :allow_indexes
GRANT CREATE ON SCHEMA public TO querymind_change;
SELECT format('GRANT %I TO querymind_change%s', r.rolname,
              CASE WHEN current_setting('server_version_num')::int >= 160000
                   THEN ' WITH INHERIT TRUE, SET FALSE' ELSE '' END)
  FROM (SELECT DISTINCT relowner FROM pg_class
         WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace) t
  JOIN pg_roles r ON r.oid = t.relowner
 WHERE NOT r.rolsuper AND r.rolname <> 'querymind_change' \gexec

-- A second lock on the door: this login may not DROP anything. Needs a superuser, so on
-- some hosted databases it is skipped.
SELECT rolsuper AS admin FROM pg_roles WHERE rolname = current_user \gset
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
\endif
\endif
\endif
