doc_id: RB-007
version: 1.0
# Broken index
Symptom: an index is marked invalid, so no query uses it and queries stay slow.
It happens when building an index without blocking the application was interrupted.
A broken index still costs time on every insert and update, and it takes up space.
First check that nobody is building it at this moment.
Rebuild it with REINDEX INDEX CONCURRENTLY, which lets the application keep working.
Rebuilding changes no data and needs about the same free disk space as the index.
Check afterwards that the index is valid.
If the name ends in _ccnew or _ccold, a rebuild was interrupted: a person removes it.
A unique index that stays broken can mean duplicate values: a person must look.
