"""Dogfood-size load check with simulated providers: no keys, no network, $0.

It runs in a temporary database that it creates and drops, so it leaves no data.
    docker compose run --rm -v "$PWD/evals:/app/evals" api python -m evals.scale_check
"""

import hashlib
import json
import os
import threading
import time
from decimal import Decimal
from urllib.parse import urlsplit

ROWS = int(os.getenv("SCALE_ROWS", "2000"))
os.environ["OPENCLAY_PRICES"] = json.dumps(
    {
        "serper": "0.001",
        "pdl": "0.01",
        "openai/gpt-4o-mini/input": "0.15",
        "openai/gpt-4o-mini/output": "0.6",
    }
)
os.environ["OPENCLAY_OPENAI_BASE_URL"] = "http://localhost:9/v1"
os.environ["OPENCLAY_REQUESTS_PER_SECOND"] = "100000"

import subprocess  # noqa: E402

from sqlalchemy import URL, create_engine, make_url, text  # noqa: E402

# Work in a throwaway database so the test suite's database stays clean. Set it
# before importing shared.db, which connects on import.
base = make_url(os.getenv("DATABASE_URL") or URL.create(
    "postgresql+psycopg",
    username="openclay",
    password=os.getenv("POSTGRES_PASSWORD"),
    host="postgres",
    database="openclay",
))
SCRATCH = f"openclay_scale_{os.getpid()}"
admin = create_engine(base, isolation_level="AUTOCOMMIT")
with admin.connect() as c:
    c.execute(text(f"CREATE DATABASE {SCRATCH}"))
os.environ["DATABASE_URL"] = base.set(database=SCRATCH).render_as_string(False)
subprocess.run(["alembic", "upgrade", "head"], check=True, capture_output=True)

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from shared import pages, providers  # noqa: E402
from shared.db import engine, workers  # noqa: E402
from shared.models import Job, Receipt  # noqa: E402
from shared.provider_runtime import Result  # noqa: E402


def score(text):
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)


def fake(request):
    host = request.url.host
    if host == "google.serper.dev":
        domain = json.loads(request.content)["q"].split()[0]
        return httpx.Response(200, json={"organic": [{"link": f"https://{domain}/about"}]})
    if host == "api.peopledatalabs.com":
        site = request.url.params["website"]
        return httpx.Response(
            200,
            json={
                "status": 200,
                "id": site,
                "employee_count": score(site) % 1000,
                "industry": ["software", "fintech", "retail"][score(site) % 3],
            },
        )
    prompt = json.loads(request.content)["messages"][-1]["content"]
    if prompt.startswith("Judge only"):
        answer = {"value": score(prompt) % 2 == 0}
    else:
        page = json.loads(prompt.split("Use null if unsupported. ", 1)[1])["pages"][0]
        answer = {"value": "Series B", "source_url": page["url"], "quote": "Series B"}
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(answer)}}],
            "usage": {"prompt_tokens": 400, "completion_tokens": 30},
        },
    )


real_init = providers.Providers.__init__
providers.Providers.__init__ = lambda self, db, transport=None: real_init(
    self, db, transport=transport or httpx.MockTransport(fake)
)
pages.download = lambda url, robots=False: Result(
    {"text": "" if robots else f"{urlsplit(url).hostname} raised a Series B round."}
)

from api.main import app  # noqa: E402
from worker.engine import work_one  # noqa: E402

stop = threading.Event()


def consume():
    while not stop.is_set():
        with Session(engine) as db, db.begin():
            worked = work_one(db)
        if not worked:
            stop.wait(0.2)


def timed(label, results, call):
    start = time.perf_counter()
    response = call()
    seconds = time.perf_counter() - start
    assert response.is_success, f"{label}: {response.status_code} {response.text[:300]}"
    results[label] = round(seconds, 2)
    return response


def wait(api, run_id):
    while True:
        status = api.get(f"/runs/{run_id}").json()
        if status["status"] not in ("queued", "running"):
            return status
        time.sleep(0.5)


def main():
    server = uvicorn.Server(uvicorn.Config(app, port=8100, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.1)
    threads = [threading.Thread(target=consume, daemon=True) for _ in range(workers)]
    for t in threads:
        t.start()

    api = httpx.Client(base_url="http://127.0.0.1:8100", timeout=600)
    for provider in ("serper", "pdl"):
        api.post("/keys", json={"provider": provider, "key": "simulated-key-0000"})
    t = {}
    csv = "website\n" + "\n".join(f"company{i}.com" for i in range(ROWS))
    table = timed(
        "import",
        t,
        lambda: api.post(
            "/tables/import",
            json={
                "csv_text": csv,
                "mapping": {"website": "website"},
                "row_key_field": "website",
                "name": f"Scale check {ROWS}",
            },
        ),
    ).json()["table_id"]
    for body in (
        {"name": "employees", "prompt": "Employee count", "source": "pdl"},
        {"name": "industry", "prompt": "Industry", "source": "pdl"},
        {"name": "stage", "prompt": "What funding stage is it at?", "source": "web", "value_type": "string"},
    ):
        r = api.post(f"/tables/{table}/research", json={**body, "input_field": "website"})
        assert r.status_code == 201, r.text
    for body in (
        {"name": "fit", "formula": "employees >= threshold", "params": {"threshold": 200}},
        {
            "name": "saas",
            "prompt": "Is this a growth-stage software company?",
            "depends_on": ["industry", "stage"],
        },
    ):
        r = api.post(f"/tables/{table}/reasoning", json=body)
        assert r.status_code == 201, r.text

    start = time.perf_counter()
    run = api.post(
        f"/tables/{table}/runs", json={"budget": "500", "cell_budget": "1"}
    ).json()
    status = wait(api, run["id"])
    t["full run"] = round(time.perf_counter() - start, 2)
    with Session(engine) as db:
        receipts = db.scalar(
            select(func.coalesce(func.sum(Receipt.cost), 0))
            .join(Job)
            .where(Job.run_id == run["id"])
        )

    grid = timed("grid load", t, lambda: api.get(f"/tables/{table}"))
    threshold = timed(
        "simulate threshold",
        t,
        lambda: api.post(
            f"/tables/{table}/simulate",
            json={
                "name": "threshold 500",
                "criterion": {
                    "name": "fit",
                    "formula": "employees >= threshold",
                    "params": {"threshold": 500},
                },
            },
        ),
    ).json()
    judged = timed(
        "simulate judgement",
        t,
        lambda: api.post(
            f"/tables/{table}/simulate",
            json={
                "name": "judgement",
                "budget": "50",
                "criterion": {
                    "name": "saas",
                    "prompt": "Is this a software company past its seed round?",
                    "depends_on": ["industry", "stage"],
                },
            },
        ),
    ).json()
    timed("apply", t, lambda: api.post(f"/scenarios/{threshold['id']}/apply", json={}))
    timed("undo", t, lambda: api.post(f"/scenarios/{threshold['id']}/undo"))
    stop.set()
    for t in threads:
        t.join()

    print(
        json.dumps(
            {
                "rows": ROWS,
                "workers": workers,
                "seconds": t,
                "grid_bytes": len(grid.content),
                "run": {k: status.get(k) for k in ("status", "done", "failed", "skipped", "spent")},
                "receipts_total": str(receipts),
                "spent_equals_receipts": Decimal(str(status.get("spent", "-1"))) == receipts,
                "threshold_summary": threshold["summary"],
                "judgement_summary": judged["summary"],
            },
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    try:
        main()
    finally:
        engine.dispose()
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {SCRATCH} WITH (FORCE)"))
