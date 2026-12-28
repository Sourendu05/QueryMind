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
2. **Proposal:** read the exact SQL, then Approve or Reject (approver).
3. **Results:** compare the time before and after.
4. **Demo controls:** make a lock wait, reset, and type your own SQL (SELECT only).
5. **Audit and metrics:** who did what, tool times, errors, tokens and cost.

The same actions are available as an API at `http://localhost:8000/docs`.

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
