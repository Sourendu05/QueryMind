-- Made-up warehouse data. products.supplier_id has no index on purpose.
-- Run once by db/warehouse.sh, as the administrator of an empty database.
\set ON_ERROR_STOP on
SELECT setseed(0.42) \g /dev/null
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

-- The tables belong to their own ordinary role, so the agent may get its rights and
-- create indexes without getting the administrator's.
CREATE ROLE warehouse_owner NOLOGIN;
GRANT warehouse_owner TO CURRENT_USER WITH SET TRUE, INHERIT TRUE;
GRANT CREATE ON SCHEMA public TO warehouse_owner;
ALTER TABLE suppliers OWNER TO warehouse_owner;
ALTER TABLE products OWNER TO warehouse_owner;
