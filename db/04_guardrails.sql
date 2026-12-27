\set ON_ERROR_STOP on
\connect shopdb
CREATE FUNCTION block_agent_drop() RETURNS event_trigger LANGUAGE plpgsql AS $$
BEGIN
  IF session_user = 'sp08_change' THEN
    RAISE EXCEPTION 'DROP is blocked for the change role';
  END IF;
END $$;
CREATE EVENT TRIGGER no_agent_drop ON sql_drop EXECUTE FUNCTION block_agent_drop();

-- One narrow reset for the demo button. The agents never use it.
CREATE FUNCTION demo_reset() RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  DROP INDEX IF EXISTS public.idx_orders_customer_created;
  SELECT pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE usename = 'sp08_app' AND pid <> pg_backend_pid();
  SELECT public.pg_stat_statements_reset();
$$;
REVOKE ALL ON FUNCTION demo_reset() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION demo_reset() TO sp08_app;

\connect agentdb
\ir agentdb.sql

\connect agentdb_test
\ir agentdb.sql
