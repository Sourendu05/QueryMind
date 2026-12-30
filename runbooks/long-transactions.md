doc_id: RB-008
version: 1.0
# Long open transactions
Symptom: the database slowly gets worse, and cleaning up does not help.
A transaction that stays open keeps its locks until it commits or rolls back.
While it is open, VACUUM cannot remove rows that were deleted after it started.
The state "idle in transaction" means the application opened it and then did nothing.
Look at how long the oldest transaction has been open, and which user opened it.
More than five minutes is worth asking about on a database that serves a web page.
An index does not fix this.
A person asks the owner of the session to commit or roll back.
Never end a session automatically.
