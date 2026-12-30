-- The login of the made-up warehouse application (app/traffic.py). Safe to run again.
\set ON_ERROR_STOP on
-- APP_PASSWORD arrives already scrambled (db/warehouse.sh), so no statistics keep it.
\getenv app_pw APP_PASSWORD
SELECT 'CREATE ROLE warehouse_app LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'warehouse_app') \gexec
ALTER ROLE warehouse_app PASSWORD :'app_pw' CONNECTION LIMIT 8;
-- If the program hangs, PostgreSQL itself ends the transaction and undoes it.
ALTER ROLE warehouse_app SET idle_in_transaction_session_timeout = '90s';
ALTER ROLE warehouse_app SET lock_timeout = '90s';
GRANT SELECT, UPDATE (stock) ON products TO warehouse_app;
