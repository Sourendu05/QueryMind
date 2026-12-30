-- The login of the made-up warehouse application (app/traffic.py). Safe to run again: the
-- inventory container runs it at every start, so an existing volume gets it too.
\set ON_ERROR_STOP on
-- Otherwise the statistics would keep the text of ALTER ROLE, with the password in it.
SET pg_stat_statements.track_utility = off;
\getenv app_pw APP_PASSWORD
SELECT 'CREATE ROLE warehouse_app LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'warehouse_app') \gexec
ALTER ROLE warehouse_app PASSWORD :'app_pw' CONNECTION LIMIT 8;
-- If the program hangs, PostgreSQL itself ends the transaction and undoes it.
ALTER ROLE warehouse_app SET idle_in_transaction_session_timeout = '90s';
ALTER ROLE warehouse_app SET lock_timeout = '90s';
GRANT SELECT, UPDATE (stock) ON products TO warehouse_app;
