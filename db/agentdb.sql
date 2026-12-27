-- The app's own storage. Run for agentdb and again for agentdb_test.
\set ON_ERROR_STOP on
CREATE EXTENSION vector;
-- The app may add to the audit log and read it, never change or delete it.
CREATE TABLE audit_log (
  id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL, event text NOT NULL, case_id text, detail jsonb);
GRANT CREATE ON SCHEMA public TO sp08_agent;
GRANT SELECT, INSERT ON audit_log TO sp08_agent;
GRANT USAGE ON SEQUENCE audit_log_id_seq TO sp08_agent;
