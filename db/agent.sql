-- What the agent needs in shopdb. Safe to run again on an existing database; no data is
-- erased. setup.sh runs it; an older database needs it once:
--   docker compose exec db psql -U postgres -d shopdb -f /opt/setup/agent.sql
\set ON_ERROR_STOP on

-- "What if this index existed?" without creating it.
CREATE EXTENSION IF NOT EXISTS hypopg;

-- One narrow reset for the demo button. The agents never use it.
CREATE OR REPLACE FUNCTION demo_reset() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  made text;
BEGIN
  -- Only indexes this app created: its own prefix, and the name used by older versions.
  FOR made IN SELECT indexname FROM pg_indexes WHERE schemaname = 'public'
      AND (indexname LIKE 'qm\_idx\_%' OR indexname = 'idx_orders_customer_created')
  LOOP
    EXECUTE format('DROP INDEX public.%I', made);
  END LOOP;
  PERFORM pg_terminate_backend(pid) FROM pg_stat_activity
   WHERE usename = 'sp08_app' AND pid <> pg_backend_pid();
  PERFORM public.pg_stat_statements_reset();
END $$;
REVOKE ALL ON FUNCTION demo_reset() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION demo_reset() TO sp08_app;
