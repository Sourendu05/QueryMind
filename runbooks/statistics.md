doc_id: RB-006
version: 1.0
# Dead rows and stale statistics
Symptom: queries became slower after many rows were updated or deleted.
An update or delete leaves dead rows that still take up space until vacuum removes them.
The planner uses statistics, which are refreshed by ANALYZE.
Compare dead rows, and rows changed since the last analyze, with the size of the table.
More than a fifth of the table is worth acting on.
A person runs VACUUM ANALYZE on the table, or ANALYZE when only statistics are old.
Check that autovacuum is switched on for the table.
A new index does not remove dead rows and does not refresh statistics.
