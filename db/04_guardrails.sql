\set ON_ERROR_STOP on
\connect shopdb
CREATE FUNCTION block_agent_drop() RETURNS event_trigger LANGUAGE plpgsql AS $$
BEGIN
  IF session_user = 'sp08_change' THEN
    RAISE EXCEPTION 'DROP is blocked for the change role';
  END IF;
END $$;
CREATE EVENT TRIGGER no_agent_drop ON sql_drop EXECUTE FUNCTION block_agent_drop();

\connect agentdb
\ir agentdb.sql

\connect agentdb_test
\ir agentdb.sql
