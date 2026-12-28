# QueryMind

Finds why a PostgreSQL database is slow or blocked, asks a human to approve one fixed fix
(adding an index), applies it, and measures again. All data is made up.

## First-time setup

You need Docker (Rancher Desktop or Docker Engine) and a Gemini API key.

1. Copy `.env.example` to `.env` and fill in every password and key.
2. Create the database. **`setup.sh` erases all data in it.**

   ```powershell
   docker compose up -d --build --wait db
   docker compose exec db bash /opt/setup/setup.sh
   ```

3. Start the API and the web page, load the runbooks, and run the slow query once so there is something to
   find:

   ```powershell
   docker compose up -d --build
   docker compose exec api python -m app.rag ingest
   docker compose exec api python -m app.benchmark
   ```

Run `docker compose restart api` again whenever you rerun `setup.sh`.

A database created before the SQL box existed needs its login once (erases nothing):

```powershell
docker compose up -d --build
docker compose exec db bash -c 'psql -q -U postgres -d shopdb -v reader_pw="$MONITOR_PASSWORD" -f /opt/setup/reader.sql'
```

## Use

Open `http://localhost:8501` and sign in with a key from `.env`. The approver key can do
everything; the viewer key can look and create cases.

1. **Investigate:** describe the symptom. Read the evidence, plan and runbooks.
2. **Proposal:** read the exact SQL, then Approve or Reject (approver). Approve within
   10 minutes of the proposal; after that, investigate again.
3. **Results:** compare the time before and after.
4. **Demo controls:** make a lock wait, reset, and type your own SQL (SELECT only).
5. **Audit and metrics:** who did what, tool times, errors, tokens and cost.

The same actions are available as an API at `http://localhost:8000/docs`.

## Standby (optional)

A second PostgreSQL server that keeps a read-only copy of the first, so replication lag can
be measured. There is **no failover**: the app never switches to it. A copy is not a backup,
because a mistake is copied too.

```powershell
docker compose --profile standby up -d --build
docker compose --profile standby stop standby
```

The first line starts it and the second stops it. Without it, replication is `unavailable`.
**Stop it before running the tests.**

A database set up before the standby existed needs `REPLICATION_PASSWORD` in `.env` and then
its login once (erases nothing):

```powershell
docker compose up -d --build
docker compose exec db bash /opt/setup/replication.sh
```

To see real lag, pause the standby, change something (Reset on the web page), investigate,
then resume:

```powershell
docker compose --profile standby exec standby psql -U postgres -c "SELECT pg_wal_replay_pause()"
docker compose --profile standby exec standby psql -U postgres -c "SELECT pg_wal_replay_resume()"
```

If the standby cannot catch up (it was off for long, or the `db` volume was deleted and
created again), delete its copy and start it again:

```powershell
docker compose --profile standby rm -sf standby
docker volume rm querymind_standbydata
docker compose --profile standby up -d
```

## Backup drill

Backs up `shopdb`, restores it into `shopdb_restore`, compares the row counts, prints the
time taken and removes only `shopdb_restore`.

```powershell
docker compose up -d --build db
docker compose exec db bash /opt/setup/backup_drill.sh
```

It stops if `shopdb_restore` already exists. The backup file is deleted afterwards, so this
is a test of restoring, not a kept backup.

## Monitoring (optional)

Grafana shows connections and lock waits, using Prometheus and postgres-exporter. Add
`GRAFANA_PASSWORD=` with a password of your own to `.env`, then:

```powershell
docker compose --profile monitoring up -d --build
```

Open `http://localhost:3000` and sign in as `admin` with that password. Press **Lock** on the
web page to see a waiting session appear. To stop it:

```powershell
docker compose --profile monitoring stop grafana prometheus exporter
```

## AWS

[infra/main.tf](infra/main.tf) creates one EC2 server in `ap-northeast-1`, reached only
through CloudFront. **It costs money while it exists.** Sign in first (`aws configure sso`
or `aws configure`, with `--profile querymind`), and in every new terminal:

```powershell
$env:AWS_PROFILE="querymind"
$env:AWS_REGION="ap-northeast-1"
```

Once, create a private bucket for Terraform's memory file (bucket names are unique
worldwide; put yours in `main.tf`):

```powershell
aws s3api create-bucket --bucket querymind-tfstate-YOURNAME --create-bucket-configuration LocationConstraint=ap-northeast-1
aws s3api put-bucket-versioning --bucket querymind-tfstate-YOURNAME --versioning-configuration Status=Enabled
```

Create `infra/terraform.tfvars` (not committed) with a public subnet and its network:

```text
vpc_id    = "vpc-xxxxxxxx"
subnet_id = "subnet-xxxxxxxx"
```

If a colleague uses the same account, also set `name = "querymind-yourname"` there and use
your own bucket. Without permission to create IAM roles, set `existing_instance_profile`.

```powershell
terraform -chdir=infra init
terraform -chdir=infra plan
terraform -chdir=infra apply
```

Stop the server when you are not using it (its disk and IP address are still charged):

```powershell
aws ec2 stop-instances --instance-ids YOUR-INSTANCE-ID
aws ec2 start-instances --instance-ids YOUR-INSTANCE-ID
```

After the project is assessed, remove everything with `terraform -chdir=infra destroy`, then
delete the state bucket and any `/querymind/` parameters in the AWS console.

## Test

```powershell
docker compose run --rm --build tests
```

Tests use an offline fake model and keep their records in `agentdb_test`. They share
the real `shopdb`: each run removes the demo index, clears the query statistics and
ends a running lock demo.

## Limits

- One shared approver key, so the audit shows "approver", not a person.
- The role that creates the index must own the tables, so the database alone does not stop
  it from emptying them. The protection is that the code runs one fixed statement.
- At most 10 new cases per minute.
- The token and cost figures count diagnosis calls only, not runbook search.
- The SQL box shows at most 100 rows and about 1 MB. One gigantic value can still make the
  API container restart, because its memory is limited to 512 MB.
- On AWS, HTTPS ends at CloudFront. It reaches the server over plain HTTP, so keep the data
  made up.
