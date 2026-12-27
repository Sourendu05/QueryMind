\set ON_ERROR_STOP on
CREATE EXTENSION pg_stat_statements;

CREATE TABLE customers (
  id int PRIMARY KEY, name text NOT NULL, city text NOT NULL);
CREATE TABLE orders (
  id bigint PRIMARY KEY, customer_id int NOT NULL REFERENCES customers(id),
  status text NOT NULL, total_amount numeric(10,2) NOT NULL,
  created_at timestamptz NOT NULL);

-- PostgreSQL lets only a table's owner create an index on it.
-- Limit of this design: an owner could give itself the revoked rights back. The real
-- protection is that app/executor.py runs only the one fixed CREATE INDEX statement.
GRANT CREATE ON SCHEMA public TO sp08_change;
ALTER TABLE customers OWNER TO sp08_change;
ALTER TABLE orders OWNER TO sp08_change;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON orders FROM sp08_change;
-- Keep UPDATE on customers: the foreign-key check needs it.
REVOKE INSERT, DELETE, TRUNCATE ON customers FROM sp08_change;

GRANT SELECT ON customers, orders TO sp08_monitor, sp08_app;
GRANT UPDATE ON orders TO sp08_app;
