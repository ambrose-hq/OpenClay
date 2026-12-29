"""Why an answer failed, from the reply of a service to the run and the cell."""

import json
import time
from decimal import Decimal

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import insert, select, text
from test_http_column import add as add_http
from test_http_column import save_key, web  # noqa: F401
from test_providers import SECRET, fake
from test_research import add, imported, run
from test_runs import OPTIONS, sheet
from test_workspaces import account

from shared import provider_runtime
from shared import providers as module
from shared.credentials import seal
from shared.models import Job, ProviderKey, Receipt, Row
from shared.provider_runtime import ProviderError, Result, Throttled, price
from shared.providers import Providers
from shared.runs import start
from worker.engine import work_one

PRICES = {
    "serper": 0.001,
    "youcom": 0.005,
    "openai/demo/input": 1,
    "openai/demo/output": 1,
    "anthropic/demo/input": 1,
    "anthropic/demo/output": 1,
    "adaption/demo/input": 1,
    "adaption/demo/output": 1,
    "pdl": 0.1,
    "hunter.contacts": 0.03,
    "apollo.contact": 0.03,
    "reoon": 0.001,
}
PAGE = "https://example.org/about"
FOUND = {"organic": [{"link": PAGE}]}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("OPENCLAY_PRICES", json.dumps(PRICES))
    monkeypatch.setenv("OPENCLAY_REQUESTS_PER_SECOND", "100000")
    monkeypatch.setenv("OPENCLAY_ADAPTION_REQUESTS_PER_SECOND", "100000")
    monkeypatch.setattr(provider_runtime.time, "sleep", lambda _: None)
    provider_runtime.bucket.cache_clear()
    yield
    provider_runtime.bucket.cache_clear()


def save(db, *names):
    for name in names:
        db.add(ProviderKey(provider=name, ciphertext=seal(name, SECRET)))
    db.flush()


@pytest.fixture
def replies(monkeypatch):
    """What each service answers, by the start of its host. The rest is unreachable."""
    known = {"google.serper.dev": httpx.Response(200, json=FOUND)}

    def handle(request):
        reply = known.get(request.url.host)
        if reply is None:
            raise httpx.ConnectError("private address")
        return reply

    original = Providers.__init__
    monkeypatch.setattr(
        Providers,
        "__init__",
        lambda self, db, *, transport=None: original(
            self, db, transport=httpx.MockTransport(handle)
        ),
    )
    monkeypatch.setattr(
        module, "fetch_page", lambda *_: Result({"text": "We have 430 staff."})
    )
    return known


def last(client, table):
    grid = client.get(f"/v1/tables/{table}").json()
    row, column = grid["rows"][0]["id"], grid["columns"][0]["id"]
    return client.get(f"/v1/tables/{table}/cells/{row}/{column}/last-try").json()


@pytest.mark.parametrize(
    "provider, status, body, cause",
    [
        ("openai", 401, {"error": {"code": "invalid_api_key"}}, "key_refused"),
        ("openai", 403, {"error": {"message": "Country"}}, "refused"),
        ("openai", 429, {"error": {"type": "insufficient_quota"}}, "no_credit"),
        ("openai", 429, {"error": {"code": "credit_balance_exhausted"}}, "no_credit"),
        ("openai", 429, {"error": {"code": "project_spend_limit_exceeded"}}, "no_credit"),
        ("openai", 429, {"error": {"code": "rate_limit_exceeded"}}, "too_many"),
        ("openai", 429, {"error": {"code": "slow_down"}}, "too_many"),
        ("openai", 429, {}, "limit"),
        ("openai", 503, {}, "no_answer"),
        ("openai", 200, {"choices": []}, "no_answer"),
        ("openai", 200, [], "no_answer"),
        ("anthropic", 401, {}, "key_refused"),
        ("anthropic", 402, {}, "no_credit"),
        ("anthropic", 403, {}, "refused"),
        (
            "anthropic",
            400,
            {"error": {"message": "Your credit balance is too low to access"}},
            "no_credit",
        ),
        ("anthropic", 400, {"error": {"message": "Bad request"}}, "no_answer"),
        (
            "anthropic",
            429,
            {"error": {"details": {"error_code": "enforced_spend_limit_reached"}}},
            "no_credit",
        ),
        ("anthropic", 429, {"error": {"type": "rate_limit_error"}}, "too_many"),
        ("anthropic", 529, {}, "no_answer"),
        ("adaption", 401, {}, "key_refused"),
        ("adaption", 429, {}, "too_many"),
        ("serper", 400, {"message": "Not enough credits"}, "refused"),
        ("serper", 403, {"message": "Unauthorized."}, "refused"),
        ("serper", 429, {}, "limit"),
        ("serper", 500, {}, "no_answer"),
        ("youcom", 401, {}, "key_refused"),
        ("youcom", 402, {}, "no_credit"),
        ("youcom", 403, {}, "refused"),
        ("youcom", 429, {"error": "spend_cap_exceeded"}, "no_credit"),
        ("youcom", 429, {}, "too_many"),
        ("pdl", 401, {}, "key_refused"),
        ("pdl", 402, {}, "no_credit"),
        ("pdl", 429, {}, "too_many"),
        ("apollo", 401, {}, "key_refused"),
        (
            "apollo",
            422,
            {"error_details": {"code": "AUTH.AUTHENTICATION.API_KEY_REQUIRED"}},
            "key_refused",
        ),
        ("apollo", 403, {}, "refused"),
        ("apollo", 429, {}, "too_many"),
        ("hunter", 401, {}, "key_refused"),
        ("hunter", 403, {"errors": [{"details": "Rate limit"}]}, "too_many"),
        ("hunter", 403, {"errors": [{"id": "no_api_access"}]}, "refused"),
        ("hunter", 429, {"errors": [{"id": "too_many_requests"}]}, "no_credit"),
        ("hunter", 429, {"errors": [{"id": "restricted_account"}]}, "refused"),
        ("reoon", 401, {}, "refused"),
        ("reoon", 429, {}, "limit"),
        ("reoon", 200, {"status": "error", "reason": "Something"}, "refused"),
        ("reoon", 200, {"status": "new"}, "no_answer"),
        ("reoon", 200, {}, "no_answer"),
    ],
)
def test_each_refusal_gets_its_documented_cause(db, provider, status, body, cause):
    client = fake(db, provider, lambda _: httpx.Response(status, json=body))
    ask = {
        "serper": lambda: client.search("a"),
        "youcom": lambda: client.search_youcom("a"),
        "pdl": lambda: client.company("example.org"),
        "apollo": lambda: client.people("example.org", "Head", 1),
        "hunter": lambda: client.hunter_contacts("example.org", "Head", 1),
        "reoon": lambda: client.check_email("a@example.org"),
    }.get(provider, lambda: client.chat(provider, "demo", "a"))
    with pytest.raises(ProviderError) as caught:
        ask()
    assert caught.value.why == f"{cause}:{provider}"
    assert isinstance(caught.value, Throttled) == (status == 429)  # Retried as before.


@pytest.mark.parametrize("charset", ["idna", "zlib", "rot13", "punycode", "made-up"])
@pytest.mark.parametrize("status", [401, 429])
def test_a_reply_cannot_choose_how_it_is_read(client, db, replies, charset, status):
    """An odd charset must not change what a refused call costs."""
    replies["api.openai.com"] = httpx.Response(
        status,
        headers={"content-type": f"application/json; charset={charset}"},
        content=b'{"error": {"code": "credit_balance_exhausted"}}' + b"-a" * 100_000,
    )
    save(db, "serper", "openai")
    table = imported(client)
    add(client, table, model="demo")
    done = run(client, db, table)
    cause = "key_refused" if status == 401 else "no_credit"
    assert done["failures"] == {f"{cause}:openai": 1}
    assert Decimal(done["spent"]) == Decimal("0.001")  # Only the search.
    receipt = db.scalar(select(Receipt).filter_by(step="chat"))
    assert receipt.cost == 0 and receipt.result["_failed"]


def test_a_missing_key_a_missing_price_and_silence(db, monkeypatch):
    with pytest.raises(ProviderError) as caught:
        Providers(db).company("example.org")
    assert caught.value.why == "no_key:pdl"
    for name, service in (("openai/demo/input", "openai"), ("youcom.page", "youcom")):
        monkeypatch.setenv("OPENCLAY_PRICES", "{}")
        with pytest.raises(ProviderError) as caught:
            price(name)
        assert caught.value.why == f"no_price:{service}"
    monkeypatch.setenv("OPENCLAY_PRICES", json.dumps(PRICES))

    def silent(_):
        raise httpx.ReadTimeout("private")

    with pytest.raises(ProviderError) as caught:
        fake(db, "serper", silent).search("a")
    assert caught.value.why == "no_answer:serper"
    with pytest.raises(ProviderError) as caught:
        fake(db, "youcom", silent).search_youcom("a")
    assert caught.value.why == "no_answer:youcom"
    assert caught.value.cost == Decimal("0.005")  # Assume that it was charged.


def model(status, body):
    return {"api.openai.com": httpx.Response(status, json=body)}


@pytest.mark.parametrize(
    "keys, prices, answers, reason",
    [
        ((), PRICES, {}, "no_key:search"),
        (("youcom",), {**PRICES, "youcom": None}, {}, "no_price:youcom"),
        (("serper",), {"serper": 0.001}, {}, "no_price:openai"),
        (("serper",), PRICES, {}, "no_key:openai"),
        (("serper", "openai"), PRICES, model(401, {}), "key_refused:openai"),
        (
            ("serper", "openai"),
            PRICES,
            model(429, {"error": {"code": "credit_balance_exhausted"}}),
            "no_credit:openai",
        ),
        (("serper", "openai"), PRICES, model(500, {}), "no_answer:openai"),
        # Serper has no key, so the refusal of You.com is the one to fix.
        (
            ("youcom",),
            PRICES,
            {"ydc-index.io": httpx.Response(401, json={})},
            "key_refused:youcom",
        ),
    ],
)
def test_the_reason_reaches_the_run_and_the_cell(
    client, db, monkeypatch, replies, keys, prices, answers, reason
):
    monkeypatch.setenv(
        "OPENCLAY_PRICES", json.dumps({k: v for k, v in prices.items() if v})
    )
    replies.update(answers)
    save(db, *keys)
    table = imported(client)
    assert add(client, table, model="demo").is_success
    done = run(client, db, table)
    assert (done["status"], done["failed"], done["failures"]) == (
        "completed",
        1,
        {reason: 1},
    )
    assert done["conflicts"] == []
    assert client.get(f"/v1/tables/{table}").json()["run"]["failures"] == {reason: 1}
    assert last(client, table) == {
        "run_id": done["id"],
        "status": "failed",
        "reason": reason,
    }


def test_a_search_without_a_key_is_not_blamed_when_the_other_finds_nothing(
    client, db, replies
):
    replies["ydc-index.io"] = httpx.Response(200, json={"results": {"web": []}})
    save(db, "youcom", "openai")
    table = imported(client)
    add(client, table, model="demo")
    done = run(client, db, table)
    assert done["unsupported"] == 1 and "failures" not in done
    assert last(client, table)["reason"] is None


def test_pages_that_cannot_be_read_say_so_but_still_count_as_before(
    client, db, monkeypatch, replies
):
    def closed(*_):
        raise ProviderError("Page unavailable")

    monkeypatch.setattr(module, "fetch_page", closed)
    save(db, "serper", "openai")
    table = imported(client)
    add(client, table, model="demo")
    done = run(client, db, table)
    assert done["unsupported"] == 1 and done["failed"] == 0 and "failures" not in done
    assert last(client, table) == {
        "run_id": done["id"],
        "status": "unsupported",
        "reason": "page",
    }


def test_pages_without_an_answer_are_not_called_unreadable(client, db, replies):
    nothing = {"value": None, "source_url": None, "quote": None}
    replies["api.openai.com"] = httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(nothing)}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 9},
        },
    )
    save(db, "serper", "openai")
    table = imported(client)
    add(client, table, model="demo")
    assert run(client, db, table)["unsupported"] == 1
    assert last(client, table)["reason"] is None


@pytest.mark.parametrize(
    "status, cause",
    [(401, "refused"), (403, "refused"), (429, "too_many"), (500, "no_answer")],
)
def test_a_web_service_column_says_why(client, db, web, status, cause):  # noqa: F811
    web.status = status
    table = imported(client)
    assert add_http(client, table).is_success
    assert run(client, db, table)["failures"] == {f"{cause}:http": 1}


def test_a_web_service_column_misses_its_saved_key(client, db, web):  # noqa: F811
    table = imported(client)
    save_key(client)
    headers = {"Authorization": "Bearer {{secret.acme}}"}
    assert add_http(client, table, headers=headers).is_success
    db.execute(text("delete from http_secrets"))
    assert run(client, db, table)["failures"] == {"no_key:http": 1}


def test_an_unknown_error_is_never_explained(db):
    def broken(*_):
        raise ValueError("customer value 42")

    run = start(db, sheet(db, 1), OPTIONS)
    work_one(db, broken)
    assert run.checkpoint["failures"] == {"other": 1}
    assert db.scalar(select(Job.reason)) == "other"


def test_a_later_answer_removes_the_reason_and_a_kept_answer_shows_it(
    client, db, replies
):
    save(db, "serper", "openai")
    good = {"value": 430, "source_url": PAGE, "quote": "430 staff"}
    answer = httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(good)}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 9},
        },
    )
    replies.update(model(401, {}))
    table = imported(client)
    add(client, table, model="demo")
    assert run(client, db, table)["failures"] == {"key_refused:openai": 1}
    replies["api.openai.com"] = answer
    assert run(client, db, table)["done"] == 1
    assert last(client, table)["status"] == "done"
    # Ask again. The old answer stays, and the last try says why it failed.
    replies["api.openai.com"] = httpx.Response(401, json={})
    db.execute(text("update response_cache set fetched_at = 'epoch'"))
    db.execute(text("delete from company_facts"))
    again = client.post(
        f"/v1/tables/{table}/runs",
        json={"budget": 1, "cell_budget": 1, "refresh_before": "2999-01-01T00:00:00Z"},
    )
    assert again.is_success, again.text
    while work_one(db):
        pass
    assert last(client, table)["reason"] == "key_refused:openai"
    grid = client.get(f"/v1/tables/{table}").json()
    row, column = grid["rows"][0], grid["columns"][0]["id"]
    assert row["values"][str(column)] == 430
    # A person's own answer needs no explanation.
    path = f"/v1/tables/{table}/cells/{row['id']}/{column}"
    assert client.put(path + "/correction", json={"value": 500}).is_success
    assert client.get(path + "/last-try").json() is None


def cell(client, table):
    grid = client.get(f"/v1/tables/{table}").json()
    return grid["rows"][0], grid["columns"][0]["id"]


def test_a_reused_answer_removes_the_reason(client, db, replies):
    """An edit that is undone brings the old answer back without a new try."""
    save(db, "openai")
    good = {"value": "fine"}
    replies["api.openai.com"] = httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(good)}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 9},
        },
    )
    table = imported(client)
    column = {"name": "note", "instruction": "Describe {{count}}", "model": "demo"}
    made = client.post(f"/v1/tables/{table}/ai", json=column)
    assert made.is_success, made.text
    assert run(client, db, table)["done"] == 1
    path = f"/v1/tables/{table}/rows/{cell(client, table)[0]['id']}"
    before = cell(client, table)[0]["inputs"]
    replies["api.openai.com"] = httpx.Response(401, json={})
    assert client.patch(path, json={"inputs": {**before, "count": "7"}}).is_success
    assert run(client, db, table)["failures"] == {"key_refused:openai": 1}
    assert last(client, table)["reason"] == "key_refused:openai"
    assert client.patch(path, json={"inputs": before}).is_success
    assert run(client, db, table)["skipped"] == 1
    assert last(client, table) is None


def test_an_applied_preview_removes_the_reason(client, db, replies):
    save(db, "openai")
    replies["api.openai.com"] = httpx.Response(401, json={})
    table = imported(client)
    fact = {"name": "staff", "source": "input", "input_field": "count"}
    assert add(client, table, **fact).is_success
    judge = {"name": "fit", "prompt": "Is it big?", "depends_on": ["staff"]}
    made = client.post(f"/v1/tables/{table}/reasoning", json={**judge, "model": "demo"})
    assert made.is_success, made.text
    assert run(client, db, table)["failed"] == 1
    row = cell(client, table)[0]["id"]
    path = f"/v1/tables/{table}/cells/{row}/{made.json()['id']}/last-try"
    assert client.get(path).json()["status"] == "failed"
    rule = {"name": "fit", "formula": "staff > 100"}
    draft = client.post(
        f"/v1/tables/{table}/simulate", json={"name": "a", "criterion": rule}
    ).json()
    assert client.post(f"/v1/scenarios/{draft['id']}/apply", json={}).is_success
    assert client.get(path).json() is None


def test_a_waiting_try_keeps_the_last_reason(client, db, replies):
    table = imported(client)
    add(client, table, model="demo")
    first = run(client, db, table)
    limits = {"budget": 1, "cell_budget": 1}
    assert client.post(f"/v1/tables/{table}/runs", json=limits).is_success
    assert last(client, table)["run_id"] == first["id"]


def test_the_cause_survives_a_resume(client, db):
    """The first step is saved as failed. A restart must not ask or blame again."""
    run = start(db, sheet(db, 1), OPTIONS | {"budget": "1"})
    calls = []

    def refused(_):
        calls.append(1)
        raise ProviderError("private detail", why="key_refused:openai")

    def execute(*args):
        meter = args[-1]
        meter.provider = "openai"
        try:
            meter.call("first", Decimal("0.5"), refused)
        except ProviderError:
            meter.call("second", Decimal("0.9"), lambda _: Result({}, Decimal("0.9")))
            raise

    run.budget = Decimal("0.6")
    work_one(db, execute)
    assert run.status == "paused" and run.checkpoint["reason"] == "budget"
    saved = db.scalar(select(Receipt).filter_by(step="first"))
    assert saved.result == {"_failed": True, "_why": "key_refused:openai"}
    limits = {"budget": 2, "cell_budget": 1}
    assert client.post(f"/runs/{run.id}/resume", json=limits).is_success
    work_one(db, execute)
    assert calls == [1] and run.checkpoint["failures"] == {"key_refused:openai": 1}


def test_a_settled_charge_says_that_no_answer_came(client, db):
    from shared.provider_runtime import LostResponse

    run = start(db, sheet(db, 1), OPTIONS)

    def lost(_):
        raise LostResponse("private")

    def execute(*args):
        args[-1].call("search", Decimal(1), lost)

    work_one(db, execute)
    job = db.scalar(select(Job))
    body = {"job_id": job.id, "step": "search", "outcome": "charged"}
    assert client.post(f"/runs/{run.id}/resolve", json=body).is_success
    assert client.post(f"/runs/{run.id}/resume").is_success
    work_one(db, execute)
    assert job.reason == "no_answer:serper"


def test_a_key_in_a_reply_is_kept_nowhere(client, db, replies, caplog):
    caplog.set_level("DEBUG")
    leak = "sk-made-up-7718-in-a-reply"
    replies.update(model(401, {"error": {"message": f"Incorrect key {leak} {SECRET}"}}))
    save(db, "serper", "openai")
    table = imported(client)
    add(client, table, model="demo")
    done = run(client, db, table)
    assert done["failures"] == {"key_refused:openai": 1}
    shown = json.dumps(
        [done, last(client, table), client.get(f"/v1/tables/{table}").json()]
    )
    names = db.scalars(
        text("select table_name from information_schema.tables where table_schema='public'")
    ).all()
    stored = "".join(
        str(db.execute(text(f'select t::text from "{name}" t')).all()) for name in names
    )
    assert "key_refused:openai" in stored
    for secret in (leak, SECRET):
        assert secret not in shown + stored + caplog.text


def test_per_cell_has_its_own_pause(db):
    def execute(*args):
        args[-1].call("paid", Decimal("0.5"), lambda _: Result({}, Decimal(0)))

    run = start(db, sheet(db, 1), OPTIONS | {"cell_budget": "0"})
    work_one(db, execute)
    assert run.status == "paused" and run.checkpoint["reason"] == "cell budget"
    assert Decimal(run.checkpoint["spent"]) == 0


def test_only_the_workspace_itself_sees_a_reason(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice-reasons")
    _, bob = account(db, "bob-reasons")
    client.headers.update(alice)
    upload = {
        "csv_text": "Site\nexample.org",
        "mapping": {"Site": "domain"},
        "row_key_field": "domain",
    }
    table = client.post("/v1/tables/import", json=upload).json()["table_id"]
    root = f"/v1/tables/{table}"
    question = {"name": "size", "input_field": "domain", "prompt": "How many?"}
    column = client.post(root + "/research", json=question).json()["id"]
    limits = {"budget": 1, "cell_budget": 1}
    rid = client.post(root + "/runs", json=limits).json()["id"]
    while work_one(db):
        pass
    row = client.get(root).json()["rows"][0]["id"]
    path = f"{root}/cells/{row}/{column}/last-try"
    assert client.get(path).json()["reason"] == "no_key:search"
    client.headers.update(bob)
    assert client.get(path).json() is None
    assert client.get(f"/v1/runs/{rid}").status_code == 404


def test_thousands_of_failures_stay_quick_and_small(client, db):
    run = start(db, sheet(db, 5000), OPTIONS | {"sample_size": 1})
    column = run.scope["stages"][0]["id"]
    planned = set(db.scalars(select(Job.row_id).filter_by(run_id=run.id)))
    rows = [r for r in db.scalars(select(Row.id)) if r in set(run.scope["row_ids"])]
    db.execute(
        insert(Job),
        [
            {"run_id": run.id, "row_id": r, "column_id": column, "input_hash": "0" * 64}
            for r in rows
            if r not in planned
        ],
    )
    db.execute(
        text("update jobs set status='failed', reason='no_key:openai' where run_id=:r"),
        {"r": run.id},
    )
    run.status = "completed"
    run.checkpoint = {
        **run.checkpoint,
        "failed": 5000,
        "failures": {"no_key:openai": 5000},
    }
    db.flush()
    began = time.perf_counter()
    reply = client.get(f"/runs/{run.id}")
    took = time.perf_counter() - began
    print(f"\n5,000 failures: {len(reply.content)} bytes in {took * 1000:.0f} ms")
    assert reply.json()["failures"] == {"no_key:openai": 5000}
    assert reply.json()["conflicts"] == [] and len(reply.content) < 1000
    assert took < 1
