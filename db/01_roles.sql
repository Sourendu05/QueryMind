\set ON_ERROR_STOP on
-- Otherwise the statistics would keep the text of CREATE ROLE, with the passwords in it.
SET pg_stat_statements.track_utility = off;
-- Start clean, so this file can be run again at any time.
DROP DATABASE IF EXISTS shopdb WITH (FORCE);
DROP DATABASE IF EXISTS agentdb WITH (FORCE);
DROP DATABASE IF EXISTS agentdb_test WITH (FORCE);
DROP ROLE IF EXISTS sp08_monitor, sp08_change, sp08_app, sp08_agent, sp08_reader;

CREATE ROLE sp08_monitor LOGIN PASSWORD :'monitor_pw';
CREATE ROLE sp08_change  LOGIN PASSWORD :'change_pw';
CREATE ROLE sp08_app     LOGIN PASSWORD :'app_pw';
CREATE ROLE sp08_agent   LOGIN PASSWORD :'agent_pw';

GRANT pg_monitor TO sp08_monitor;
ALTER ROLE sp08_monitor SET default_transaction_read_only = on;
ALTER ROLE sp08_monitor SET statement_timeout = '5s';
ALTER ROLE sp08_monitor SET lock_timeout = '2s';
ALTER ROLE sp08_change  SET statement_timeout = '60s';
ALTER ROLE sp08_change  SET lock_timeout = '3s';

CREATE DATABASE shopdb;
CREATE DATABASE agentdb;
CREATE DATABASE agentdb_test;  -- used only by the tests
