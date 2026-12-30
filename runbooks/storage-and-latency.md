doc_id: RB-009
version: 1.0
# Storage and latency
Symptom: disk storage is full or nearly full, or reading and writing the disk is slow.
Use only measured numbers: free storage, average read time and average write time.
If a number is unavailable, say so. Never guess how full a disk is.
A full disk stops the database, so free space is urgent.
A person can enlarge the disk, or remove files that are not part of the database.
Slow disk reads and writes make everything slow, not only one page.
A person checks the disk's type and limits, and what else uses the same disk.
An index does not fix a slow or full disk; it needs storage too.
The agent only advises here and changes nothing.
