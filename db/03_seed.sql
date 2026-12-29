\set ON_ERROR_STOP on
SELECT setseed(0.42);
INSERT INTO customers
SELECT g, 'Customer ' || g,
       (ARRAY['Pune','Mumbai','Delhi','Chennai','Bengaluru'])[1 + g % 5]
FROM generate_series(1, 50000) g;
INSERT INTO orders
SELECT g, 1 + floor(random() * 50000)::int,
       (ARRAY['new','paid','shipped'])[1 + floor(random() * 3)::int],
       round((random() * 5000)::numeric, 2),
       timestamptz '2026-01-01' + random() * interval '360 days'
FROM generate_series(1, 1000000) g;
VACUUM ANALYZE;  -- a new database is then as ready as an old one
