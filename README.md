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

3. Start the API, load the runbooks, and run the slow query once so there is something to
   find:

   ```powershell
   docker compose up -d --build api
   docker compose exec api python -m app.rag ingest
   docker compose exec api python -m app.benchmark
   ```

Run `docker compose restart api` again whenever you rerun `setup.sh`.

## Use

Open `http://localhost:8000/docs`, click **Authorize** and paste a key from `.env`.

1. `POST /cases` with a symptom, for example "Finding a customer's orders is slow".
2. Read the plan and statistics in the reply.
3. `POST /cases/{case_id}/approve` (approver key).
4. `POST /demo/reset` removes the index so you can start again.

## Test

```powershell
docker compose run --rm --build tests
```

Tests use the separate `agentdb_test` database and an offline fake model.

## Limits

- One shared approver key, so the audit shows "approver", not a person.
- The role that creates the index must own the tables, so the database alone does not stop
  it from emptying them. The protection is that the code runs one fixed statement.
- At most 10 new cases per minute.
