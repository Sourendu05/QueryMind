doc_id: RB-005
version: 1.0
# Too many connections
Symptom: an application cannot open a new database connection, or waits for one.
Every server has a limit, the setting max_connections.
Compare the number of open connections with that limit.
Look at which database, user and state hold the connections.
Many idle connections from one user suggest a pool that is too large or never closes.
An index does not fix a shortage of connections.
A person checks the application's connection pool and its settings.
Never end sessions automatically to make room.
