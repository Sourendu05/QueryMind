-- The login for the web page's SQL box: it may read two tables and nothing else.
-- Safe to run again on an existing database; it erases nothing.
\set ON_ERROR_STOP on
SELECT 'CREATE ROLE sp08_reader LOGIN'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sp08_reader') \gexec
ALTER ROLE sp08_reader PASSWORD :'reader_pw' CONNECTION LIMIT 3;
ALTER ROLE sp08_reader SET default_transaction_read_only = on;
ALTER ROLE sp08_reader SET statement_timeout = '5s';
ALTER ROLE sp08_reader SET lock_timeout = '2s';
-- Keep typed queries out of the statistics, so they cannot hide the slow query.
ALTER ROLE sp08_reader SET pg_stat_statements.track = 'none';
GRANT SELECT ON customers, orders TO sp08_reader;
