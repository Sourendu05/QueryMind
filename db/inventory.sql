-- Made-up warehouse data. products.supplier_id has no index on purpose.
\set ON_ERROR_STOP on
\getenv monitor_pw MONITOR_PASSWORD
\set reader_pw :monitor_pw
\getenv change_pw CHANGE_PASSWORD
\set allow_indexes yes
SELECT setseed(0.42);
CREATE TABLE suppliers (id int PRIMARY KEY, name text NOT NULL, country text NOT NULL);
CREATE TABLE products (
  id int PRIMARY KEY, supplier_id int NOT NULL REFERENCES suppliers(id),
  title text NOT NULL, stock int NOT NULL, price numeric(10,2) NOT NULL);
INSERT INTO suppliers
SELECT g, 'Supplier ' || g, (ARRAY['India','Japan','Brazil'])[1 + g % 3]
FROM generate_series(1, 2000) g;
INSERT INTO products
SELECT g, 1 + floor(random() * 2000)::int, 'Product ' || g, floor(random() * 500)::int,
       round((random() * 900)::numeric, 2)
FROM generate_series(1, 600000) g;

-- The tables belong to their own role, not to the administrator.
CREATE ROLE inventory_owner NOLOGIN;
ALTER TABLE suppliers OWNER TO inventory_owner;
ALTER TABLE products OWNER TO inventory_owner;
VACUUM ANALYZE;

\ir /opt/setup/other_database.sql

-- Run the slow query a few times, so there is something to investigate.
SELECT pg_stat_statements_reset() \g /dev/null
SELECT 'SELECT id, title, stock FROM products WHERE supplier_id = 42 ORDER BY title'
  FROM generate_series(1, 30) \gexec
