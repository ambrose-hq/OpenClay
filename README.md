# OpenClay

Open-source AI research spreadsheet. Work in progress.

## Local development

Run `docker compose up --build` with Docker Desktop or Docker Engine and Compose.
Open [the web app](http://localhost:3000) or [the API health check](http://localhost:8000/health).
The API applies migrations before starting. The worker connects to PostgreSQL
and waits for shutdown until job processing is implemented.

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
