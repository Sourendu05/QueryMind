# QueryMind

An AI agent that finds out why a PostgreSQL database is slow or blocked, suggests one checked fix,
and proves with measurements that it helped. **A person approves the fix before anything changes.**
It is a training project (SP-08, Agentic Database Reliability Engineering). All data is made up.

![A case waiting for approval: the suggested index, the exact SQL, the risk and how to undo it](docs/images/case-approval.png)

*The agent found a slow query and suggests an index. Nothing happens until someone presses Approve.*

## Contents

1. [What it does](#what-it-does)
2. [Architecture](#architecture)
3. [Run it on your computer](#run-it-on-your-computer)
4. [Your first case](#your-first-case)
5. [The pages](#the-pages)
6. [Settings](#settings)
7. [Optional parts](#optional-parts): standby, monitoring, watcher, backup drill
8. [Connect another database](#connect-another-database)
9. [Deploy to AWS](#deploy-to-aws)
10. [Tests](#tests)
11. [Troubleshooting](#troubleshooting)
12. [Safety and limits](#safety-and-limits)
13. [Project folders](#project-folders)

## What it does

| Problem | What the agent does |
| --- | --- |
| Missing index | Tests an index without creating it, then suggests `CREATE INDEX` |
| Old statistics | Suggests `ANALYZE` (advice only on the lab database) |
| Many dead rows | Suggests `VACUUM (ANALYZE)` (advice only on the lab database) |
| Broken index | Suggests `REINDEX INDEX CONCURRENTLY` (not on the lab database) |
| Sessions waiting for a lock | Names who blocks whom. A person decides; it never ends a session |
| Too many connections, slow disk, standby lag | Explains and advises |

You can also ask questions about the data in plain English. The AI model never writes the SQL that
runs: it fills in a form, and code checks it and builds the SQL.

## Architecture

![QueryMind architecture: users reach the EC2 server through CloudFront, and the agent works on PostgreSQL in Docker and on Amazon RDS](docs/images/architecture.png)

*The system as deployed on AWS. Solid lines are the running app, numbered along one case; steps 4 to 6
repeat until the agent has an answer. Dashed lines are setup and updates. Larger: [SVG](docs/images/architecture.svg).*

On your own computer the same containers run without the AWS parts. This is the path of one case:

```mermaid
flowchart LR
    ask[A person describes the problem] --> agent[AI model picks read-only tools]
    agent --> rules[Code checks the rules]
    rules -->|safe fix found| approve{A person approves?}
    rules -->|no safe fix| advice[Advice only]
    approve -->|yes| fix[Run one fix once] --> measure[Measure again]
    approve -->|no| closed[Rejected]
    measure -->|same rows, at least 20% faster| done[Completed]
    measure -->|otherwise| person[Escalated: a person looks]
```

| Part | Built with |
| --- | --- |
| Web page (`ui`) | React, TypeScript and Tailwind, served by nginx |
| API and agent (`api`) | Python 3.12, FastAPI, LangGraph, MCP tools |
| Databases (`db`, `standby`) | PostgreSQL 17 with pgvector and HypoPG |
| Monitoring | postgres-exporter, Prometheus, Grafana |
| Cloud | Terraform: CloudFront, EC2, Amazon RDS |

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run it on your computer

Works on Windows, macOS and Linux. Python and Node are **not** needed: everything runs in Docker.

### What you need

- **Git**
- **Docker with Compose**: [Docker Desktop](https://docs.docker.com/get-started/get-docker/),
  [Rancher Desktop](https://rancherdesktop.io/) (choose the `dockerd (moby)` engine), or Docker Engine
  on Linux. Keep about 10 GB of disk and 4 GB of memory free.
- **Two keys for the AI model**, unless you only want the offline trial in step 3:
  - a chat model from any provider with an OpenAI-style API (address, model name and key);
  - a Gemini key from [Google AI Studio](https://aistudio.google.com/apikey), used only to search the
    runbooks, which are short written procedures.

Check that Docker is running. Both commands must print a version:

```shell
docker version
docker compose version
```

### Step 1: get the code

```shell
git clone https://github.com/Sourendu05/QueryMind.git
cd QueryMind
```

Run every later command in this folder.

### Step 2: create the settings file

This copies `.env.example` to `.env` and fills in random passwords and access keys. Do it once: a second
run would replace passwords that the database already uses.

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
$text = [IO.File]::ReadAllText("$PWD\.env")
foreach ($name in "ADMIN_PASSWORD", "MONITOR_PASSWORD", "CHANGE_PASSWORD", "APP_PASSWORD", "AGENT_PASSWORD",
                  "REPLICATION_PASSWORD", "GRAFANA_PASSWORD", "VIEWER_API_KEY", "APPROVER_API_KEY") {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $text = $text -replace "(?m)^$name=\r?$", ("$name=" + -join ($bytes | ForEach-Object { $_.ToString("x2") }))
}
[IO.File]::WriteAllText("$PWD\.env", $text)
```

**macOS or Linux:**

```bash
cp .env.example .env
for name in ADMIN_PASSWORD MONITOR_PASSWORD CHANGE_PASSWORD APP_PASSWORD AGENT_PASSWORD \
            REPLICATION_PASSWORD GRAFANA_PASSWORD VIEWER_API_KEY APPROVER_API_KEY; do
  sed -i.bak "s/^$name=\$/$name=$(openssl rand -hex 24)/" .env
done
rm .env.bak
```

`.env` holds secrets. Git ignores it; never share it.

### Step 3: add your AI model

Open `.env` in an editor and fill in these lines, without spaces or quotes:

```text
GOOGLE_API_KEY=your Gemini key
LLM_BASE_URL=the provider's address, usually ending in /v1
LLM_MODEL=the model's name at that provider
LLM_API_KEY=your key for that provider
```

The model must support tool calling.

**Offline trial without any key:** set `LLM_PROVIDER=fake` instead. A simple stand-in answers with
"Offline answer." Everything else is real, so you can try the approval and the measurement. It
handles only a few questions, such as the one in [Your first case](#your-first-case).

### Step 4: create the database

The first build downloads images and takes some minutes.

```shell
docker compose up -d --build --wait db
docker compose exec db bash /opt/setup/setup.sh
```

It ends with `Database ready`: 50,000 made-up customers and 1,000,000 orders.
**`setup.sh` erases all data, so run it only the first time** or to start over.

### Step 5: start the app

```shell
docker compose up -d --build
docker compose exec api python -m app.rag ingest
docker compose exec api python -m app.benchmark
```

The second line loads the runbooks and prints `ingested 9 chunks`. The third runs a slow query, so that
the agent has something to find.

### Step 6: sign in

Open **http://localhost:8501**. The access key is the value of `APPROVER_API_KEY` in `.env`.

| Key | May do |
| --- | --- |
| `APPROVER_API_KEY` | Everything: approve fixes, use the demo buttons, change modes, delete cases |
| `VIEWER_API_KEY` | Look, open and stop cases, ask about the data |

Refreshing the page signs you out, because the key is never saved.

### Stop, start and remove

```shell
docker compose stop       # stop, keep the data
docker compose up -d      # start again
docker compose --profile "*" down -v    # remove everything, including the data
```

After you change `.env`, run `docker compose up -d`. A plain restart does not read it again.

## Your first case

1. On **Case**, type `Finding a customer's orders is slow` and press **Investigate**.
2. Watch the steps. Blue-green ones were chosen by the AI model, purple ones are checks done by code.
3. Read the suggested fix: the exact SQL, the risk, how to undo it and the time left (10 minutes).
4. Press **Approve and measure**. The app creates the index and times the same query again.

![The finished case: 19.6 ms before and 0.2 ms after, with the same results](docs/images/case-fixed.png)

*The result, with every tool call listed below it. The query is timed 15 times before and after.*

To try again, open **Demo** and press **Reset**. It removes the index and runs the slow query again.

> The pictures come from a fresh install with the offline trial model, so the answer reads
> "Offline answer." A real model writes a short explanation there.

## The pages

### Case

Describe a problem and read the answer first, the details below. **Show evidence** opens the query plan,
statistics, blockers and runbooks. If you have the slow query itself, open **Paste the slow query**; it
needs real values. **Stop** ends an investigation, but never a fix that is already running. If a fix did
not help enough, the agent looks once more in a follow-up case. A deleted case leaves the list, but its
audit lines stay.

### Ask your data

![Ask your data: a SELECT and its result table](docs/images/ask-your-data.png)

*A `SELECT` runs as typed, read-only. A question in plain English is turned into a checked `SELECT`.*

The page shows how it understood a question, and the SQL. It can join two linked tables, filter, count, add up and
sort. It can't do totals per month or percentages, and says so. Write dates as `2026-12-31` and put names
in quotes: quoted text, numbers and emails are hidden from the model. Requests to change data are refused.

### Databases

![Databases: one session waiting for a lock, and the state of shopdb](docs/images/databases.png)

*Who waits for whom right now, which databases are connected, and what the agent may do on each.*

Below that are health numbers, measured every minute: connections, time to connect, read and write
latency, and standby lag. A number that can't be measured says "Unavailable" and why.

### Demo

![Demo: buttons to make a lock, make a query slow and start again](docs/images/demo.png)

*Make something go wrong on purpose, then ask about it on the Case page. Approver only.*

### Audit

![Audit: model calls, cases by status and the time of each tool](docs/images/audit.png)

*What the app did, how long each tool took, and the tokens and estimated cost.* **Activity** lists who
did what.

The same actions are available as an API, described at **http://localhost:8000/docs**.

## Settings

All settings are in `.env`. An empty line means the default.

| Setting | Meaning |
| --- | --- |
| `ADMIN_PASSWORD` | PostgreSQL administrator, for setup only. The app never gets it |
| `MONITOR_PASSWORD`, `CHANGE_PASSWORD`, `APP_PASSWORD`, `AGENT_PASSWORD` | The app's own database logins, each with few rights |
| `REPLICATION_PASSWORD` | Login of the standby copy |
| `GRAFANA_PASSWORD` | Grafana's `admin` user |
| `VIEWER_API_KEY`, `APPROVER_API_KEY` | Keys for signing in to the web page and the API |
| `LLM_PROVIDER` | `custom` (default) or `fake` (offline) |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | Your chat model |
| `GOOGLE_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIM` | Runbook search. After changing the model, load the runbooks again (step 5) |
| `WATCHER` | `on`: open cases automatically. Default `off` |
| `OTHER_DATABASES`, `DB_<NAME>_...` | [More databases](#connect-another-database) |
| `CLOUDWATCH_ACCESS_KEY`, `CLOUDWATCH_SECRET_KEY` | Optional disk numbers of Amazon RDS |
| `UI_BIND` | Where the web page listens. Default `127.0.0.1:8501`, this computer only |

The database keeps the passwords it was created with. To change one later, start over with
`docker compose --profile "*" down -v` and steps 4 and 5; this erases all data.

## Optional parts

### Standby copy

A second PostgreSQL server keeps a live, read-only copy, so replication lag can be measured. The app never
switches to it, and a copy is not a backup.

```shell
docker compose --profile standby up -d --build
docker compose --profile standby stop standby
```

The first line starts it, the second stops it. **Stop it before running the tests.** To see real lag, pause
it, press **Reset** on the Demo page, look at **Databases**, then resume:

```shell
docker compose --profile standby exec standby psql -U postgres -c "SELECT pg_wal_replay_pause()"
docker compose --profile standby exec standby psql -U postgres -c "SELECT pg_wal_replay_resume()"
```

### Monitoring with Grafana

```shell
docker compose --profile monitoring up -d --build
```

Open **http://localhost:3000** and sign in as `admin` with `GRAFANA_PASSWORD`.

![Grafana: connections and locks of the database, with one session waiting](docs/images/grafana.png)

*Press Lock on the Demo page, and "Waiting on a lock" turns red. It watches the local server only.*

To stop it: `docker compose --profile monitoring stop grafana prometheus exporter`

### Watcher

With `WATCHER=on` the app looks for slow queries, waiting sessions and unhealthy numbers by itself and
opens a case, at most 6 an hour for each database. **Every case is a paid model call.** Then run
`docker compose up -d api`. A database in Auto mode is always watched.

### Backup drill

Backs up `shopdb`, restores it under another name, compares the row counts and removes the copy:

```shell
docker compose exec db bash /opt/setup/backup_drill.sh
```

### Scorecard

Asks the real model ten planted problems, three times each. It changes the database, so it runs in a
throwaway copy that the last line deletes:

```shell
docker compose -p qmscore up -d --build --wait db
docker compose -p qmscore exec db bash /opt/setup/setup.sh
docker compose -p qmscore exec db psql -U postgres -d shopdb -c "ALTER TABLE orders SET (autovacuum_enabled = false)"
docker compose -p qmscore run --rm --build -e SCORECARD_OK=yes api python -m app.scorecard
docker compose -p qmscore down -v
```

## Connect another database

The agent can also look after other PostgreSQL databases (14 or newer; 16 or newer to test index ideas).
**Use made-up data or get written permission first:** table and column names and query text without its
values go to the AI model.

**1. Add it to `.env`.** The name is your choice (small letters, digits, `_`); here `crm`. Invent new passwords:
step 2 creates the logins with them. Without the reader password there is no **Ask your data**;
without the change password the agent only advises.

```text
OTHER_DATABASES=standby,crm
DB_CRM_HOST=mydb.abc123.ap-northeast-1.rds.amazonaws.com
DB_CRM_DATABASE=crm
DB_CRM_PASSWORD=
DB_CRM_READER_PASSWORD=
DB_CRM_CHANGE_PASSWORD=
```

**2. Create the logins.** It asks for that database's administrator, saves neither the name nor the
password, changes no data and says what was not allowed:

```shell
docker compose run --rm --build connect crm
```

**3. On the Databases page press "Check again".** An approver then chooses what the agent may do there:

| Mode | What happens |
| --- | --- |
| **Watch** (the start) | It finds problems and advises |
| **Ask** | It prepares a fix and waits for Approve |
| **Auto** | It fixes without asking, within the kinds of fixes, daily limit and end date you set |

**Stop Auto now** ends every Auto permission at once, and a fix that does not help switches Auto off.
The lab database `shopdb` always asks. **Allow test queries** lets a case time its own `SELECT` there.

<details>
<summary><b>Firewalls, Amazon RDS, certificates and more settings</b></summary>

- **Firewall:** allow port 5432 only from the server that runs QueryMind, or from your own IP address. Never
  from `0.0.0.0/0`.
- **Amazon RDS needs its own parameter group:** `pg_stat_statements` in `shared_preload_libraries` (restart
  needed) to find slow queries, and `track_io_timing` = 1 for latency. Amazon's certificates are
  already in the images.
- **Indexes:** the command asks before it gives the right to create them. That right is the table owner's, who
  can also change and delete rows; the app itself runs only its four fixed statements. If the tables belong
  to the administrator, the right is not given and the agent only advises.
- **CloudWatch (optional):** a key that may only do `cloudwatch:GetMetricData` adds free storage and disk
  latency.
- **Encryption** is required, and the server must prove its identity (`verify-full`). For your own certificate
  authority, put the file in a `certs` folder, set `DB_CRM_SSLROOTCERT=/app/certs/FILE.pem`, rebuild the
  API, and run [db/other_database.sql](db/other_database.sql) by hand instead of step 2.
  `DB_CRM_SSLMODE=disable` is only for a database on this computer.
- **A database on this computer, outside Docker:** the host is `host.docker.internal`.
- **Use the direct address**, not a connection pooler, which can drop the read-only mode.
- **Other names:** `DB_CRM_PORT`, `DB_CRM_USER`, `DB_CRM_READER_USER`, `DB_CRM_CHANGE_USER`.
- Run step 2 again when new tables were added.

</details>

## Deploy to AWS

This builds the system in the [diagram](#architecture). **It costs money while it exists:** roughly US$45 to
50 a month for the server and US$25 for the database (estimates; check the AWS pricing pages).

First finish [Run it on your computer](#run-it-on-your-computer): the scripts reuse your `.env`. They are
PowerShell scripts. On macOS or Linux, install PowerShell 7 and use `pwsh -File` in place of
`powershell -ExecutionPolicy Bypass -File`.

### 1. Tools and sign-in

Install the [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) and
[Terraform](https://developer.hashicorp.com/terraform/install) 1.10 or newer. Your AWS user must be allowed
to manage EC2, RDS, CloudFront, S3, IAM roles, Systems Manager and Secrets Manager.

```powershell
aws configure --profile querymind
```

Use the region `ap-northeast-1`. If your company uses a sign-in portal, use
`aws configure sso --profile querymind`. In every new terminal, set these two:

```powershell
$env:AWS_PROFILE = "querymind"
$env:AWS_REGION = "ap-northeast-1"
```

`aws sts get-caller-identity` must now show your account.

### 2. A bucket for Terraform's state

Bucket names are unique worldwide, so replace `YOURNAME`:

```powershell
$bucket = "querymind-tfstate-YOURNAME"
aws s3api create-bucket --bucket $bucket --create-bucket-configuration LocationConstraint=ap-northeast-1
aws s3api put-bucket-versioning --bucket $bucket --versioning-configuration Status=Enabled
terraform -chdir=infra init "-backend-config=bucket=$bucket"
```

### 3. Your network

The default network of the account works. Find it, one of its subnets, and your own internet address:

```powershell
aws ec2 describe-vpcs --filters Name=is-default,Values=true --query "Vpcs[].VpcId" --output text
aws ec2 describe-subnets --filters Name=default-for-az,Values=true --query "Subnets[].[SubnetId,AvailabilityZone]" --output text
(Invoke-RestMethod https://checkip.amazonaws.com).Trim()
```

Put them in a new file, `infra/terraform.tfvars`. Git ignores it.

```text
vpc_id    = "vpc-xxxxxxxx"
subnet_id = "subnet-xxxxxxxx"
my_ip     = "203.0.113.10"
```

Only `my_ip` may reach the database and SSH from outside. Another network needs a public subnet,
subnets in at least two zones, and DNS hostnames switched on. If you may not create IAM roles, also
set `existing_instance_profile`.

### 4. Create everything

```powershell
terraform -chdir=infra plan
terraform -chdir=infra apply
```

Read the plan, then type `yes`. It takes several minutes and prints `url`, the web address, and
`instance_id`.

### 5. Fill the RDS database

This creates 600,000 made-up products and the logins, and connects the database to the app on your computer.
The administrator's password is read from AWS Secrets Manager and never saved.

```powershell
powershell -ExecutionPolicy Bypass -File db\aws-warehouse.ps1
```

On the **Databases** page of your local app, `warehouse` now says "Connected".

### 6. Send the settings to the server

```powershell
powershell -ExecutionPolicy Bypass -File deploy\settings.ps1
```

The first run creates `.env.aws` from your `.env`, with **new** passwords and access keys for the server, and stores
it encrypted in AWS. Later, edit `.env.aws` and run it again. **The server must be able to reach
`LLM_BASE_URL`**; an address that works only on your computer or network does not work there.

### 7. Start the app on the server

In the AWS console open **EC2**, **Instances**, `querymind`, **Connect**, **Session Manager**, **Connect**. Then:

```bash
sudo cloud-init status --wait
sudo git clone https://github.com/Sourendu05/QueryMind.git /opt/querymind
sudo bash /opt/querymind/deploy/deploy.sh
```

The script builds the images, creates the data the first time, and lists the running containers. Open the
`url` from step 4 and sign in with a key from `.env.aws`.

### Update, stop and remove

**Update:** push to GitHub, then run `sudo bash /opt/querymind/deploy/deploy.sh` on the server. It also
reads the settings again and keeps the data.

**Pause to save money** (disks and the fixed address still cost a little):

```powershell
aws ec2 stop-instances --instance-ids YOUR-INSTANCE-ID
aws rds stop-db-instance --db-instance-identifier querymind-warehouse
```

Start them again with `start-instances` and `start-db-instance`. AWS starts a stopped database by itself
after 7 days.

**Remove everything:** `terraform -chdir=infra destroy`. Then delete the bucket and the parameter
`/querymind/env` in the AWS console. To remove only the database, keep the quotes, and note that the next
plain `apply` creates it again:

```powershell
terraform -chdir=infra destroy "-target=aws_db_instance.warehouse"
```

### Show real problems on the RDS database

Set `warehouse` to **Ask** or **Auto** and plant a problem. `stale`, `dead` and `slow` make old statistics, dead rows
and a missing index; `traffic 300` runs the slow query for 300 seconds; `clean` restores the settings.

```powershell
powershell -ExecutionPolicy Bypass -File db\aws-warehouse.ps1 slow
powershell -ExecutionPolicy Bypass -File db\aws-warehouse.ps1 traffic 300
```

A small program can also behave like a real warehouse application, and now and then keep a
transaction open for 40 to 60 seconds so that others wait. Watch **Locks now** on the Databases page:

```shell
docker compose --profile traffic up -d --build
docker compose --profile traffic stop traffic
```

<details>
<summary><b>SSH and the server's Grafana (optional)</b></summary>

Session Manager needs no key. For SSH, create a key on your computer:

```powershell
ssh-keygen -t ed25519 -f "$HOME\.ssh\querymind.pem"
Get-Content "$HOME\.ssh\querymind.pem.pub"
```

In Session Manager, add the printed line and move SSH to port 2222. Some networks send port 22 out through a
shared address, which the firewall would refuse:

```bash
echo 'PASTE THE PRINTED LINE' | sudo tee -a /home/ubuntu/.ssh/authorized_keys
echo 'Port 2222' | sudo tee /etc/ssh/sshd_config.d/port.conf
sudo systemctl daemon-reload
sudo systemctl restart ssh.socket
```

**Grafana on the server's own address:** add who may open it to `infra/terraform.tfvars`, for example
`grafana_from = ["203.0.113.10/32"]`, and run `terraform -chdir=infra apply`. Then open
`http://SERVER-ADDRESS:3000`. This is plain HTTP, so the password travels unencrypted.
`["0.0.0.0/0"]` opens it to the whole internet; use that only for a demo.

**Or through SSH, encrypted:** this signs in, and shows Grafana at `http://localhost:3001` while it stays open:

```powershell
ssh -i "$HOME\.ssh\querymind.pem" -p 2222 -L 3001:localhost:3000 ubuntu@SERVER-ADDRESS
```

`SERVER-ADDRESS` is the instance's public IPv4 address in the EC2 console. When your own address changes, put the new one in `my_ip` and run
`terraform -chdir=infra apply`.

</details>

**Two people in one AWS account:** use your own bucket, set `name = "querymind-yourname"` in
`terraform.tfvars`, and replace `/querymind/env` with `/querymind-yourname/env` in both files in
[deploy](deploy).

## Tests

They use the offline model, so they cost nothing. They share the lab database: the index is removed and the
query statistics are cleared. Stop the standby first.

```shell
docker compose run --rm --build test-connect
docker compose run --rm --build tests
```

The browser tests click through the real page. Run them after the others; the first run downloads a large image:

```shell
docker compose --profile test up -d --build test-ui
docker compose run --rm --build browser-tests
docker compose --profile test rm -sf test-ui test-api
```

GitHub runs all of them, and checks the Terraform files, on every push. Steps for testing by hand are in
[docs/TEST_CASES.md](docs/TEST_CASES.md).

## Troubleshooting

First look at the containers and the API's log:

```shell
docker compose ps
docker compose logs api --tail 50
```

| What you see | What to do |
| --- | --- |
| `failed to connect to the docker API` | Docker is not running. Start it and wait until it is ready |
| `port is already allocated` | Another program uses 8501, 8000 or 3000. Stop it, or change `UI_BIND` for 8501 |
| `db` keeps restarting | `ADMIN_PASSWORD` is empty in `.env` |
| Database logins fail | `.env` changed after the database was made. Start over: `docker compose --profile "*" down -v`, then steps 4 and 5 |
| "That access key was not accepted" | Copy the value after `APPROVER_API_KEY=`, without spaces. On AWS use `.env.aws` |
| "The AI model gave no usable answer" | Check `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY`. On AWS the provider's firewall must let the server in |
| `C:/Program Files/Git/opt/...: No such file` | Git Bash on Windows changes paths. Use PowerShell, or run `export MSYS_NO_PATHCONV=1` first |
| Error 429 | Your provider's limit, or the app's own: 10 new cases and 10 questions a minute |
| Runbooks were not loaded | Check `GOOGLE_API_KEY`, then run `docker compose exec api python -m app.rag ingest` |
| The agent finds no slow query | Press **Reset** on the Demo page and ask again |
| `warehouse` does not answer | Your internet address changed: update `my_ip` and run `terraform apply` |
| The standby does not catch up | `docker compose --profile standby rm -sf standby`, `docker volume rm querymind_standbydata`, start it again |
| Error 504 on the AWS address | The app is not running on the server yet: run `deploy.sh` |

## Safety and limits

- **The AI model can only read.** Code checks every table and column name and builds all SQL.
- **An approval** covers one exact statement, lasts 10 minutes, works once, and is checked again before running.
- **The app never** drops, deletes or changes rows, never ends a session, and never undoes a fix by itself.
- **Every action is in the audit log.** Audit lines are never deleted.
- **There is one shared key per role,** so the audit shows "Approver", not a name. The keys are the only
  protection of the page: use long random ones.
- **On AWS, HTTPS ends at CloudFront,** and plain HTTP goes on to the server. Keep the data made up.
- **Ask your data** shows at most 100 rows.
- **The model can be wrong.** Read the SQL and "Understood as" before you trust an answer.

What it can't find or prove: [known limitations](docs/ARCHITECTURE.md#known-limitations).

## Project folders

| Folder | Contents |
| --- | --- |
| [app](app) | The API, the agent, its tools and the safety rules (`policy.py`) |
| [ui](ui) | The web page and its browser tests |
| [db](db) | Database setup, the standby, and scripts that connect other databases |
| [runbooks](runbooks) | Nine short procedures the agent can quote |
| [infra](infra) | Terraform for AWS |
| [deploy](deploy) | Settings and deployment scripts for the server |
| [monitoring](monitoring) | Prometheus and Grafana |
| [tests](tests) | Python tests |
| [docs](docs) | [Architecture](docs/ARCHITECTURE.md), [test cases](docs/TEST_CASES.md), [API contract](docs/openapi.json) and [test evidence](docs/evidence) |
