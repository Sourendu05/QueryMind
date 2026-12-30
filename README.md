# QueryMind

An AI agent that investigates why a PostgreSQL database is slow or blocked. The model
chooses read-only tools, tests an index idea without creating it, and asks a human to approve.
The app then creates the index and measures again. All data is made up.

How it works and what it may not do: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## First-time setup

You need Docker (Rancher Desktop or Docker Engine) and two API keys: one for your chat model
provider (any with an OpenAI-style API: set `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`) and a
Gemini key (`GOOGLE_API_KEY`), used only to search the runbooks.

1. Copy `.env.example` to `.env` and fill in every password and key.
2. Create the database. **`setup.sh` erases all data in it.**

   ```powershell
   docker compose up -d --build --wait db
   docker compose exec db bash /opt/setup/setup.sh
   ```

3. Start the API and the web page, load the runbooks, and run the slow query so there is something
   to find:

   ```powershell
   docker compose up -d --build
   docker compose exec api python -m app.rag ingest
   docker compose exec api python -m app.benchmark
   ```

Run `docker compose restart api` again whenever you rerun `setup.sh`.

A database created by an older version needs this once (erases nothing):

```powershell
docker compose up -d --build
docker compose exec db bash -c 'psql -q -U postgres -d shopdb -v reader_pw="$MONITOR_PASSWORD" -f /opt/setup/reader.sql'
docker compose exec db psql -U postgres -d shopdb -f /opt/setup/agent.sql
docker compose exec api python -m app.rag ingest
```

## Use

Open `http://localhost:8501` and sign in with a key from `.env`. The approver key can do
everything; the viewer key can look, create cases, stop them and ask about the data.

1. **Case:** describe the symptom and watch each step of the agent. The answer comes first.
   If there is a fix, read the exact SQL, the risk and how to undo it, then Approve or Reject
   (approver) within 10 minutes. After approval the same page compares the time before and
   after. **Show evidence** opens the plan, statistics and runbooks. Earlier cases are listed
   beside it. If the change did not help enough, the agent looks again in a follow-up case.
   If you have the slow query, open **Paste the slow query**; it needs real values.
   **Stop** ends an investigation: a model call that is already running may finish, but its
   answer is not used. A fix that is already running is never stopped halfway.
   The approver can delete cases: one, several (**Select**) or all finished ones of a database.
   A deleted case leaves the list and can't be opened; its audit lines, approvals and costs stay.
2. **Ask your data:** a question in plain English or a `SELECT` (below).
3. **Databases:** which ones are connected, their health, who waits for a lock now, and what the
   agent may do on each.
4. **Demo:** make a lock wait, make a query slow, and reset.
5. **Audit:** totals, who did what in plain words, and the database right now.

**Ask your data** takes a question in plain English or a `SELECT`. A `SELECT` runs as typed,
without the AI model. For a question, the model only fills in a form (table, columns, filters,
total, order); code checks every name and builds the `SELECT`, and the page shows it with
"Understood as". It can join two linked tables, filter, count, add up and sort. It can't do
totals per day or month, "customers without orders" or percentages, and says so. Write dates as
`2026-12-31`, and put names in quotes: quoted text, numbers and emails are hidden from the
model. At most 10 questions a minute.

**A query that was never recorded.** The agent first looks in the database's own statistics. If the
query you mean is not there, it describes the query in a form, and code builds a **test query**. A
pasted query is used as it is. The test query runs on the read-only login, for at most 5 seconds at a
time, and is timed again after an approved fix. The page shows it above Approve, with what the agent
assumed. A fix proved this way always waits for a person, also in Auto mode. The AI model never sees
its values. They are saved with the case and erased when the case is deleted. On other databases test
queries are off until an approver allows them.

**Health** on the **Databases** page is measured every minute while it is open. A number that can't be
measured says "Unavailable" and why; it is never shown as 0.

| Number | Where it comes from |
| --- | --- |
| Connections in use, time to connect | PostgreSQL, and this app opening a new connection |
| Read and write latency | PostgreSQL 16 or newer with `track_io_timing` on, between two samples. With nothing in between, the average since the statistics began is given in words |
| Free storage | Docker's disk for the databases of this project; CloudWatch for Amazon RDS; otherwise unavailable. Measured for the agent, not shown on the page |
| Standby lag | The primary, and the standby itself |

Code compares them with fixed limits (`LIMITS` in [app/policy.py](app/policy.py)). Past a limit the
agent only advises. On Windows, Docker's disk is a virtual one: your own disk can fill up first.

**Open pages stay up to date.** Every 4 seconds each visible page asks if anything changed, and
reads its data again only then. The databases are checked when you open or return to the page
after 30 seconds, and every minute on the Databases page.

**Choose the database** in the menu at the top. Refreshing the page signs you out, because
the key is never saved. Only the light or dark theme is remembered.

**How the page is built:** React and TypeScript in [ui/src](ui/src). Docker builds it, so you
need no Node on your computer. nginx serves the files and passes `/api/...` on to the API.
After a change: `docker compose up -d --build ui`.

The same actions are available as an API at `http://localhost:8000/docs`.

**Watcher (optional):** set `WATCHER=on` in `.env`, then run `docker compose up -d api`
(a plain restart does not reread `.env`). Every minute it
looks at every database for trouble (slow queries, waiting sessions, a health number past its
limit) and opens a case by itself, at most 6 an hour for each
database. It is off by default because every case is a paid model call.
A database in **Auto** mode (below) is always watched, also with `WATCHER=off`.
Reset and Approve run the slow query many times themselves, so the watcher may open a case
for it right after them.

## Other databases

The agent also works on other PostgreSQL databases, on this computer or far away. PostgreSQL
14 or newer; 16 or newer to show plans and test index ideas. An approver chooses on the
**Databases** page what it may do on each one:

| Mode | What happens |
| --- | --- |
| **Watch** (the start) | It finds problems and advises. It changes nothing |
| **Ask** | It prepares the fix and waits for Approve, at most 10 minutes per proposal |
| **Auto** | It fixes problems without asking, under a permission given in advance |

An Auto permission lists the kinds of fixes, a limit per day and an end date. **Stop Auto
now** at the top of the page ends all of them. A fix that does not help switches Auto off
on that database. A new address in `.env` starts in Watch again, with test queries off. `shopdb` always asks, and only gets indexes.

**Allow test queries** on the same page lets a case run its own `SELECT` there, about 40 short runs
for each fix. It needs the login for **Ask your data**. Without it, such a query is only planned, and
an index for it is only advice.

| Problem | Fix |
| --- | --- |
| Missing index | `CREATE INDEX CONCURRENTLY` |
| Old statistics | `ANALYZE` |
| Many dead rows | `VACUUM (ANALYZE)` |
| Broken index | `REINDEX INDEX CONCURRENTLY` |
| Lock wait, too many connections, an old open transaction, slow server | None: it explains, a person acts |

It never deletes anything and never ends a session. There is no notification yet: look at the
list of cases. Get your trainer's agreement before showing Auto; the handbook asks for
approved changes in a lab.

**The warehouse database on Amazon RDS.** `infra/database.tf` makes one small PostgreSQL server in
AWS with made-up warehouse data (600,000 products). **It costs money while it exists**, roughly
US$25 a month (an estimate). Only the QueryMind server and the one address `my_ip` may connect.

1. Add `my_ip = "YOUR.PUBLIC.IP.ADDRESS"` to `infra/terraform.tfvars`, then
   `terraform -chdir=infra apply`.
2. Fill it and connect it. The script writes the settings into `.env`, reads the administrator's
   password from AWS Secrets Manager without showing or saving it, creates the tables and logins,
   and restarts the app:

```powershell
.\db\aws-warehouse.ps1
```

3. On the **Databases** page press **Check again**, choose `warehouse` and ask why listing one
   supplier's products is slow.

When your internet address changes, the database stops answering: put the new one in `my_ip` and
apply again. To stop paying for the database, delete it with
`terraform -chdir=infra destroy "-target=aws_db_instance.warehouse"` (keep the quotes: PowerShell
splits it without them). **The next plain
`terraform apply` creates it again**, and you pay again; to change only the server, add
`"-target=aws_instance.app"`.

**See it work by itself.** Set `warehouse` to Auto, then plant problems and let the
"application" run. New cases appear within about two minutes:

```powershell
.\db\aws-warehouse.ps1 stale
.\db\aws-warehouse.ps1 dead
.\db\aws-warehouse.ps1 slow
.\db\aws-warehouse.ps1 traffic 300
```

`.\db\aws-warehouse.ps1 clean` puts the normal settings back.

**See a real lock.** A small program behaves like a warehouse application on `warehouse`: several
sessions sell and restock products, and every few minutes one keeps its transaction open for 40 to 60
seconds, so others really wait. It always ends by itself and the total stock stays the same.

```powershell
docker compose --profile traffic up -d --build
docker compose --profile traffic stop traffic
```

The first line starts it, the second stops it. The first long lock comes after about 20 seconds.
Choose `warehouse` and open **Databases**: **Locks now** shows who waits for whom. With
`WATCHER=on` a case opens by itself. Nothing ever ends a session. While any session waits for a lock,
the agent looks at that first and offers no other fix.

### Connect a remote database

**1. Fill in `.env`.** The name is your choice (small letters, digits, `_`); here it is `crm`. Think
of new passwords; the next step creates the logins with them. Leave the reader password out to
switch off **Ask your data**, and the change password for advice only.

```text
OTHER_DATABASES=standby,warehouse,crm
DB_CRM_HOST=mydb.abc123.ap-northeast-1.rds.amazonaws.com
DB_CRM_DATABASE=crm
DB_CRM_PASSWORD=
DB_CRM_READER_PASSWORD=
DB_CRM_CHANGE_PASSWORD=
```

**2. Run one command.** It asks for that database's administrator, and saves neither the name nor
the password. It creates the logins, changes no data, and says in plain words what was not allowed:

```powershell
docker compose run --rm --build connect crm
```

**3. Open the Databases page and press "Check again".** The new database starts in Watch mode. Run
the command again when new tables were added.

The agent fixes four kinds of problems (the table above). For locks, storage, latency and connections
it only advises.

**Amazon RDS**

- **Recommended:** run QueryMind on its EC2 server in the same VPC as the database. In the database's
  security group, allow port 5432 only from the security group of that server.
- **From a laptop:** the database must be publicly accessible. Allow port 5432 only from your own IP
  address, never from `0.0.0.0/0`.
- **Parameter group:** Amazon's default one can't be edited, so make your own for these two. Add
  `pg_stat_statements` to `shared_preload_libraries` if it is not there (needs a restart); without it
  slow queries can't be found. Set `track_io_timing` to 1 (no restart); without it there is no latency.
- **Certificate:** Amazon's certificates are already in the images and are used by themselves.
- **Indexes:** the command asks before it gives the right to create them. If the tables belong to the
  administrator, that right is not given, and the agent only tells you the command.
- **Disk numbers (optional):** free storage and disk latency come from CloudWatch. Make an access key
  that may only do `cloudwatch:GetMetricData` and set `CLOUDWATCH_ACCESS_KEY` and
  `CLOUDWATCH_SECRET_KEY` in `.env`. Without it they are shown as unavailable.

**If it does not connect**, the page and the command say which kind of problem it is: address not
found, no answer (firewall), wrong password, certificate, or missing extension.

**More settings**

- `DB_CRM_PORT` (5432), and `DB_CRM_USER`, `DB_CRM_READER_USER` and `DB_CRM_CHANGE_USER` if you made
  logins with other names yourself.
- **Rights for fixes:** on PostgreSQL 17 the change login may clean up and refresh, but cannot read,
  change or delete a row. Creating indexes needs the rights of the tables' **owner**, who can also change
  and delete rows: the protection is that the app only runs its four fixed statements. Before version
  17 every fix needs this.
- **Encryption:** the connection must be encrypted and the server must prove its identity
  (`verify-full`). For a server with its own certificate authority, put that file in a `certs` folder in
  this project, set `DB_CRM_SSLROOTCERT=/app/certs/FILE.pem` and rebuild with
  `docker compose up -d --build api`. The command of step 2 can't read that file; run
  [db/other_database.sql](db/other_database.sql) by hand there. `DB_CRM_SSLMODE=disable` is only for a
  database on this computer.
- **A database on this computer, outside Docker:** the host is `host.docker.internal`, not
  `localhost`.
- **Direct address:** use the database itself, not a connection pooler. The app sets read-only
  mode and time limits for each session, which a pooler can drop.
- **Privacy:** the names of tables, columns, databases and logins, index definitions and query
  text without its values go to the AI model, and so do questions about the data. Use made-up data,
  or get written permission first.

## Scorecard

Ten planted problems, each asked three times with the real model. It changes the database,
so run it only in a throwaway copy, then delete the copy:

```powershell
docker compose -p qmscore up -d --build --wait db
docker compose -p qmscore exec db bash /opt/setup/setup.sh
docker compose -p qmscore exec db psql -U postgres -d shopdb -c "ALTER TABLE orders SET (autovacuum_enabled = false)"
docker compose -p qmscore run --rm --build -e SCORECARD_OK=yes api python -m app.scorecard
docker compose -p qmscore down -v
```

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

`terraform apply` creates everything in [infra](infra): one EC2 server in `ap-northeast-1`, reached
only through CloudFront, **and the warehouse database on Amazon RDS** (above). **Both cost money while
they exist.** Sign in first (`aws configure sso`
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

**Put the app on the server.** Once, on your computer: this makes `.env.aws` with new passwords and
access keys for the server, and stores it encrypted in AWS. Run it again after you edit `.env.aws`.

```powershell
powershell -ExecutionPolicy Bypass -File deploy\settings.ps1
```

Then in the AWS console open **EC2**, the instance, **Connect**, **Session Manager**, and run:

```bash
sudo git clone https://github.com/Sourendu05/QueryMind.git /opt/querymind
sudo bash /opt/querymind/deploy/deploy.sh
```

For every later update, push to GitHub and run only the second line. It keeps the data. Open the
`url` that Terraform printed, and sign in with a key from `.env.aws`.

Stop the server when you are not using it (its disk and IP address are still charged):

```powershell
aws ec2 stop-instances --instance-ids YOUR-INSTANCE-ID
aws ec2 start-instances --instance-ids YOUR-INSTANCE-ID
```

HTTPS ends at CloudFront: it reaches the server over plain HTTP, so keep the data made up.

After the project is assessed, remove everything with `terraform -chdir=infra destroy`, then
delete the state bucket and any `/querymind/` parameters in the AWS console.

## Test

```powershell
docker compose run --rm --build test-connect
docker compose run --rm --build tests
```

The first line tests the scripts that connect a remote database and fill the warehouse, on a server
of its own. The second uses an offline fake model and keeps its records in `agentdb_test`, but it
shares the real `shopdb`: each run removes the demo index, clears the query statistics and ends a
running lock demo.

The browser tests click through the real page in Chromium, against a second API with the
offline model and made-up keys. Run them after the tests above, not at the same time. The
first run downloads a large image. The last line removes that second API again:

```powershell
docker compose --profile test up -d --build test-ui
docker compose run --rm --build browser-tests
docker compose --profile test rm -sf test-ui test-api
```

## Limits

- One shared approver key, so the audit shows "approver", not a person. The access keys are the only
  protection of the page and the API, so use long random ones on a server.
- At most 10 new cases and 10 questions about the data per minute.
- **Ask your data** shows at most 100 rows and about 1 MB. One gigantic value can still make the
  API container restart, because its memory is limited to 512 MB.
- The Activity list searches only the lines it has loaded, at most the newest 500.
- The token and cost figures count the agent's calls and the questions, not runbook search.
- The model can be wrong. Read the test query and "Understood as" before you trust an answer.

What the agent can't find, prove or fix is listed in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#known-limitations).
