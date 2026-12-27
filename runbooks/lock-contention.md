doc_id: RB-002
version: 1.0
# Lock contention
Symptom: a statement hangs or waits and does no work.
A session that waits on another session is in a lock wait.
A lock wait is not a slow query, so an index does not fix it.
Check the wait event type and the list of blocking process IDs.
Name the blocker: the session that holds the lock.
Name the waiter: the session that is blocked.
Report how long the waiter has been waiting.
Never end a session automatically.
A human decides whether the blocker should commit, roll back or be stopped.
