doc_id: RB-004
version: 1.0
# Safe change
Use this for any change to the database, such as creating an index.
A human must approve the exact statement before it runs.
The approval expires, and it can be used only once.
Run the change with a statement timeout and a lock timeout.
Measure the query before the change, with warm-up runs and repeated runs.
Measure it again after the change, using the same method.
Check that the query returns the same results as before.
If the result is not good enough, escalate to a human.
Rollback is done by a human with DROP INDEX, never by the agent.
