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
