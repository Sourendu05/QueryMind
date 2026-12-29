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
