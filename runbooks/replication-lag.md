doc_id: RB-003
version: 1.0
# Replication lag
Symptom: a copy of the database shows old data.
Replication lag exists only when a standby server is connected.
Check the replication view on the primary for connected standbys.
If there is a standby, report the lag that was actually measured.
If there is no standby, report the status as unavailable and give the reason.
Never report zero lag or invent a number when there is no standby.
A replica is not a backup.
A mistake such as a deleted row is copied to the replica too.
Keep separate backups and test that they can be restored.
