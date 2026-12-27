doc_id: RB-001
version: 1.0
# Slow query
Symptom: the query is slow, takes a long time, or a page loads slowly.
A sequential scan that filters one column of a large table suggests an index.
First read the execution plan and look for "Seq Scan" and many rows removed by the filter.
Then check the query statistics: number of calls and average time.
Also check that the table statistics are recent, so the planner can be trusted.
An index on the filtered column can also follow the ORDER BY, to avoid a sort.
Trade-off: an index uses extra storage.
Trade-off: every insert and update becomes slower, because the index must be maintained.
Do not add an index without this evidence.
