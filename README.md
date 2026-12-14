# OpenClay

Open-source AI research spreadsheet. Work in progress.

## Local development

Run `docker compose up --build` with Docker Desktop or Docker Engine and Compose.
Open [the web app](http://localhost:3000) or [the API health check](http://localhost:8000/health).
The API applies migrations before starting. The worker polls PostgreSQL for pending cells.

Only the web and API ports bind to localhost. PostgreSQL uses a named volume
and a development password. Set `POSTGRES_PASSWORD` before first launch to
override it. Keep this unauthenticated stack local.

Run `docker compose exec api python -m pytest` to test. Stop with `docker compose down`.
Rebuild after changes. For Python development outside Compose, use Python 3.12,
install `requirements.txt`, and set `DATABASE_URL` to a
`postgresql+psycopg://` URL for a local development database.
Run `alembic upgrade head` from the repository root.

## CSV API

Send JSON to `POST /tables/import` to create a table. For example, in the
[interactive API docs](http://localhost:8000/docs), use this request body.

```json
{
  "name": "Companies",
  "csv_text": "Company,Site\nExample,https://www.Example.org/\nOther,example.org\n",
  "mapping": {"Site": "domain", "Company": "name"},
  "row_key_field": "domain",
  "key_type": "domain"
}
```

Map CSV headers to input names. Choose one mapped input as the row key.
The response includes the table ID, inserted count, duplicate line numbers
and invalid rows with reasons. Line numbers include the header and refer to
the last physical line of a record. The first valid row wins. The original
input is preserved while the domain key is normalized. Domain mode defaults
on for fields named domain, website or url. Use `"key_type": "text"` to
compare trimmed case-sensitive text instead.

- Send the same shape to `POST /tables/{table_id}/import` to append new
  keys. Keep the mapped fields and key consistent. Existing rows are skipped.
- Download `GET /tables/{table_id}/export` for inputs and the latest result
  per column, with missing results blank. Text that could be interpreted as
  a spreadsheet formula is prefixed with an apostrophe.
- Imports accept up to 10 million characters and 256 mapped columns.
  A malformed header, mapping or quoting rejects the request. Bad row widths
  and invalid keys are reported alongside successful rows.

## Provider setup

Use only on a trusted local machine. This single-workspace API has no sign-in.
Generate a Fernet key once with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
in a Python environment with the project dependencies. Store it securely as
`OPENCLAY_ENCRYPTION_KEY` in the backend environment and keep a backup separate
from PostgreSQL. Restart the services after configuration changes. Losing the
encryption key makes saved credentials unreadable.

In the local API docs, send `POST /keys` with fields `provider` and `key`.
Supported names are `openai`, `anthropic`, `serper` and `pdl`. Use
`GET /keys` to see IDs and the last four characters, then `DELETE /keys/{key_id}`
before replacing a key. Deleting a key does not revoke it at its provider.

For a compatible chat endpoint set `OPENCLAY_OPENAI_BASE_URL` to a trusted
API root including the version path. Use a separate deployment for each
compatible endpoint. For local Ollama on Docker Desktop use
`http://host.docker.internal:11434/v1` without saving an OpenAI credential.

Set `OPENCLAY_PRICES` to a JSON object. Use USD per million tokens for
`provider/model/input` and `provider/model/output`, USD per search for
`serper`, and USD per company match for `pdl`. Example for a free local model
named demo only, `{"openai/demo/input":0,"openai/demo/output":0}`. Supply the
actual rates for every paid provider. Missing prices stop requests before
dispatch. These are local cost estimates, independent of provider billing.

`OPENCLAY_REQUESTS_PER_SECOND` defaults to two per credential per worker
process. Cache entries are shared through PostgreSQL. Search results and
robots rules expire after one hour, other results after 24 hours. Provider
results can contain sensitive business data. Protect the database and backups.
The page reader accepts public HTTP(S) pages on default ports, checks robots
rules and rejects redirects, oversized responses and pages without static text.

## Running cells

For tables with configured columns, send `POST /tables/{table_id}/runs` with
`{"budget": 1, "cell_budget": 0.05}` in USD. Optional `row_ids` and
`column_ids` select a subset. Dependencies are included automatically.
Use `GET /runs/{run_id}` for status, completed, skipped, unsupported and
failed counts, spend and the pause reason. Call `POST /runs/{run_id}/stop`
or `POST /runs/{run_id}/resume` between cells. Resume accepts replacement
limits. By default, more than five failures or unsupported results in
the first ten jobs of a column pauses the run. Adjust `sample_size`
and `failure_threshold` when starting it.

The supervisor plans 250 rows at a time. Workers serialize cells within each
run to enforce budgets and can work on independent runs concurrently. A
provider call must fit the remaining budget at its maximum configured cost.
The worker records a reservation before dispatch and saves the response
independently of cell completion. If a worker dies before saving a paid
response, the next attempt pauses with an unconfirmed charge. Reconcile
the charge with the provider before starting a replacement run. Resuming
will never blindly dispatch that step again.

The engine currently supports input copies, dependent column copies and
company enrichment fields in stored recipes. The column editor and
natural-language recipes are separate work.
