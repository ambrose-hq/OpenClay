import json
from urllib.parse import quote

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_access import people  # noqa: F401
from test_research import imported, run
from test_workspaces import account
from urllib3.exceptions import ReadTimeoutError

from api.http_columns import people_only
from shared import hooks
from shared.http_column import convert, fill, hidden, pick, renamed
from shared.models import (
    CellRun,
    Evidence,
    HttpSecret,
    Job,
    Receipt,
    ResponseCache,
    Workspace,
)
from shared.provider_runtime import bucket

KEY = "sk-live-very-secret-1234"
URL = "https://api.acme.com/v1/companies?domain={{domain}}"


@pytest.fixture
def web(monkeypatch):
    """Answers in place of the internet, and remembers what was sent."""
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("OPENCLAY_REQUESTS_PER_SECOND", "1000")
    bucket.cache_clear()

    class Web:
        status, reply, headers = 200, {"company": {"staff": [{"count": "1,430"}]}}, {}
        sent = []

    web = Web()
    web.sent = []

    def request(method, url, body, headers, limit=0, timeout=10):
        web.sent.append((method, url, body and json.loads(body), headers))
        if isinstance(web.reply, Exception):
            raise web.reply
        raw = web.reply if isinstance(web.reply, bytes) else json.dumps(web.reply)
        return web.status, web.headers, raw if isinstance(raw, bytes) else raw.encode()

    monkeypatch.setattr(hooks, "request", request)
    yield web
    bucket.cache_clear()


def add(client, table, **kw):
    body = {"name": "staff", "url": URL, "path": "company.staff[0].count"}
    return client.post(
        f"/v1/tables/{table}/http", json={**body, "value_type": "number", **kw}
    )


def save_key(client, name="acme", host="api.acme.com", key=KEY):
    return client.put(f"/v1/http-keys/{name}", json={"host": host, "key": key})


def test_reads_a_value_and_shows_where_it_came_from(client, db, web):
    table = imported(client)
    assert add(client, table).status_code == 201
    assert run(client, db, table)["done"] == 1
    fact = db.scalar(select(Evidence).filter_by(table_id=table))
    assert fact.value == 1430 and fact.provider == "http"
    assert fact.quote == "company.staff[0].count: 1430"
    # Proof can be shared, so it names the website and leaves out the rest.
    assert fact.source_url == "https://api.acme.com"
    assert web.sent[0][:3] == ("GET", URL.replace("{{domain}}", "example.org"), None)


def test_several_columns_share_one_request(client, db, web):
    table = imported(client)
    add(client, table)
    add(client, table, name="first", path="company.staff", value_type="list")
    assert run(client, db, table)["done"] == 2
    assert len(web.sent) == 1


def test_the_key_is_sent_but_never_kept(client, db, web):
    table = imported(client)
    saved = save_key(client)
    assert saved.json() == {
        "name": "acme",
        "host": "api.acme.com",
        "masked": "****1234",
    }
    web.reply = {"company": {"staff": f"You sent {KEY}"}}
    made = add(
        client,
        table,
        url=URL + "&api_key={{secret.acme}}",
        headers={"Authorization": "Bearer {{secret.acme}}"},
        path="company.staff",
        value_type="string",
    )
    assert made.status_code == 201, made.text
    assert run(client, db, table)["done"] == 1
    sent = web.sent[0]
    assert sent[1].endswith("&api_key=" + KEY)
    assert sent[3]["Authorization"] == "Bearer " + KEY
    kept = [
        [(r.value, r.change) for r in db.scalars(select(CellRun))],
        [(e.source_url, e.quote, e.value) for e in db.scalars(select(Evidence))],
        [r.result for r in db.scalars(select(Receipt))],
        [r.response for r in db.scalars(select(ResponseCache))],
        client.get(f"/v1/tables/{table}").text,
        client.get(f"/v1/tables/{table}/recipe").text,
        client.get("/v1/http-keys").text,
        [db.scalar(select(HttpSecret.ciphertext))],
    ]
    assert KEY not in repr(kept)
    assert "You sent ****" in repr(kept)


def test_a_key_only_goes_to_its_own_website(client, db, web):
    table = imported(client)
    headers = {"X-Api-Key": "{{secret.acme}}"}
    assert add(client, table, headers=headers).status_code == 422
    save_key(client, host="api.other.com")
    assert add(client, table, headers=headers).status_code == 422
    save_key(client)
    assert add(client, table, headers=headers).status_code == 201
    # Moving the key to another website stops the column rather than following it.
    save_key(client, host="api.other.com")
    assert run(client, db, table)["failed"] == 1
    assert not web.sent


def test_replacing_a_key_asks_again(client, db, web):
    table = imported(client)
    save_key(client)
    trial = {
        "url": URL,
        "headers": {"X-Api-Key": "{{secret.acme}}"},
        "row_id": client.get(f"/v1/tables/{table}").json()["rows"][0]["id"],
    }
    for _ in range(2):
        assert client.post(f"/v1/tables/{table}/http/try", json=trial).is_success
    assert len(web.sent) == 1
    save_key(client, key="another-key-5678")
    assert client.post(f"/v1/tables/{table}/http/try", json=trial).is_success
    assert web.sent[1][3]["X-Api-Key"] == "another-key-5678"


@pytest.mark.parametrize(
    "change",
    [
        {"url": "http://api.acme.com/{{domain}}"},
        {"url": "https://{{domain}}/about"},
        {"url": "https://api.{{domain}}/about"},
        {"url": "https://127.0.0.1/{{domain}}"},
        {"url": "https://169.254.169.254/{{domain}}"},
        {"url": "https://localhost/{{domain}}"},
        {"url": "https://user:pass@api.acme.com/{{domain}}"},
        {"url": "https://api.acme.com:8080/{{domain}}"},
        {"url": "https://api.acme.com/fixed"},
        {"url": "https://api.acme.com/{{nothing}}"},
        {"url": URL + "&api_key=plain-text-key"},
        {"url": URL + "&key=plain-text-key"},
        {"headers": {"Authorization": "Bearer plain"}},
        {"headers": {"X-API-Key": "plain"}},
        {"headers": {"Host": "evil.com"}},
        {"headers": {"Bad name": "x"}},
        {"headers": {"X-Note": "a\r\nHost: evil.com"}},
        {"body": {"a": "{{domain}}"}},
        {"method": "POST", "body": {"login": {"apiKey": "plain"}}},
        {"method": "DELETE"},
        {"cost": "-1"},
    ],
)
def test_unsafe_requests_are_refused(client, db, web, change):
    assert add(client, imported(client), **change).status_code == 422


def test_ordinary_words_are_not_mistaken_for_keys(client, db, web):
    url = URL + "&author=jane&keyword=crm&sort_key=name"
    assert add(client, imported(client), url=url).status_code == 201


def test_values_cannot_change_the_request():
    request = {
        "method": "POST",
        "url": "https://api.acme.com/c/{{name}}?q={{name}}",
        "body": {"filter": "name is {{name}}", "size": "{{count}}"},
    }
    values = {"name": 'A&b=1/"x"}#?', "count": 430}
    done = fill(request, values, {})
    code = "A%26b%3D1%2F%22x%22%7D%23%3F"
    assert done["url"] == f"https://api.acme.com/c/{code}?q={code}"
    assert done["body"] == {"filter": 'name is A&b=1/"x"}#?', "size": 430}
    # A value that looks like a placeholder is text, not an instruction.
    done = fill(request, {"name": "{{secret.acme}}", "count": 1}, {"acme": KEY})
    assert KEY not in json.dumps(done)


@pytest.mark.parametrize("name", ["", "  ", None, "..", "."])
def test_blank_and_path_values_send_nothing(name):
    from shared.http_column import Blank

    request = {"method": "GET", "url": "https://api.acme.com/c/{{name}}/people"}
    with pytest.raises(Blank):
        fill(request, {"name": name}, {})


def test_posts_other_columns_and_follows_a_rename(client, db, web):
    table = imported(client)
    add(client, table)
    second = add(
        client,
        table,
        name="band",
        url="https://api.acme.com/band",
        method="POST",
        body={"staff": "{{ staff }}", "site": "{{domain}}"},
        path="",
        value_type="string",
    )
    assert second.json()["spec"]["depends_on"] == ["staff"]
    first = client.get(f"/v1/tables/{table}").json()["columns"][0]["id"]
    root = f"/v1/tables/{table}/columns/{first}"
    assert client.get(root + "/dependencies").json()["columns"] == ["band"]
    assert client.patch(root, json={"name": "people"}).is_success
    assert run(client, db, table)["done"] == 2
    assert web.sent[1][0] == "POST"
    assert web.sent[1][2] == {"staff": 1430, "site": "example.org"}
    assert web.sent[1][3]["Content-Type"] == "application/json"


@pytest.mark.parametrize(
    "status, reply, outcome",
    [
        (404, {}, "unsupported"),
        (200, {"company": None}, "unsupported"),
        (200, {"company": {"staff": [{"count": "many"}]}}, "unsupported"),
        (401, {}, "failed"),
        (302, {}, "failed"),
        (500, {}, "failed"),
        (200, b"<html>", "failed"),
        (200, b'{"a": NaN}', "failed"),
        (200, ReadTimeoutError(None, "", ""), "failed"),
        (200, ValueError(), "failed"),
    ],
)
def test_bad_replies_fail_only_their_cell(client, db, web, status, reply, outcome):
    web.status, web.reply = status, reply
    table = imported(client)
    add(client, table)
    assert run(client, db, table)[outcome] == 1
    assert db.scalar(select(Job.status)) == outcome


def test_the_price_counts_towards_the_budget(client, db, web):
    table = imported(client)
    add(client, table, cost="0.25")
    done = run(client, db, table)
    assert float(done["spent"]) == 0.25
    web.status = 500
    add(client, table, name="again", url=URL + "&v=2", cost="0.25")
    done = run(client, db, table)
    assert done["failed"] == 1 and float(done["spent"]) == 0.25
    count = len(web.sent)
    add(client, table, name="dear", url=URL + "&v=3", cost="5")
    assert run(client, db, table)["status"] == "paused"
    assert len(web.sent) <= count + 1  # Never the one above the cell budget.


def test_try_shows_the_whole_reply(client, db, web):
    table = imported(client)
    row = client.get(f"/v1/tables/{table}").json()["rows"][0]["id"]
    path = f"/v1/tables/{table}/http/try"
    body = {"url": URL, "path": "company.staff[0].count", "value_type": "number"}
    tried = client.post(path, json={**body, "row_id": row}).json()
    assert tried["value"] == 1430 and tried["reply"] == web.reply
    assert client.post(path, json={**body, "row_id": row + 9999}).status_code == 404
    web.status = 401
    failed = client.post(path, json={**body, "url": URL + "&v=2", "row_id": row})
    assert failed.status_code == 422 and "error 401" in failed.json()["message"]
    assert not db.scalar(select(CellRun.id).filter_by(table_id=table))


def test_try_never_waits_on_a_slow_website(client, db, web, monkeypatch):
    table = imported(client)
    row = client.get(f"/v1/tables/{table}").json()["rows"][0]["id"]
    save_key(client)
    held = []
    answer = hooks.request

    def request(*args):
        held.append(db.in_transaction())
        return answer(*args)

    monkeypatch.setattr(hooks, "request", request)
    monkeypatch.setattr("time.sleep", lambda seconds: pytest.fail("waited"))
    path = f"/v1/tables/{table}/http/try"
    body = {"url": URL, "row_id": row, "headers": {"X-Key": "{{secret.acme}}"}}
    web.status, web.headers = 429, {"Retry-After": "60"}
    slow = client.post(path, json=body)
    assert slow.status_code == 422 and "slow down" in slow.json()["message"]
    assert len(web.sent) == 1
    # A good reply is kept, so trying again or running the column is free.
    web.status = 200
    for _ in range(2):
        assert client.post(path, json=body).status_code == 200
    assert len(web.sent) == 2 and held == [False, False]


@pytest.mark.parametrize(
    "key", ["sk/live/very\"secret", "sk+live/very=secret", "123456789012"]
)
def test_a_repeated_key_is_hidden_however_it_is_written(key):
    spelled = "".join(f"\\u{ord(c):04x}" for c in key)
    raw = '{"a": "%s", "b": ["x %s y"], "%s": 1, "c": %s, "d": 5, "e": true}' % (
        spelled,
        key.replace('"', '\\"').replace("/", "\\/"),
        quote(key, safe=""),
        key if key.isdecimal() else 0,
    )
    seen = hidden(json.loads(raw), [key])
    assert seen["a"] == "****" and seen["b"] == ["x **** y"] and seen["****"] == 1
    assert seen["c"] in ("****", 0) and seen["d"] == 5 and seen["e"] is True
    assert key not in json.dumps(seen) and (seen["c"] == 0) != key.isdecimal()


def test_one_workspace_cannot_use_every_connection(client, db, web):
    from api import limits
    from shared.workspaces import workspace_id

    table = imported(client)
    row = client.get(f"/v1/tables/{table}").json()["rows"][0]["id"]
    path = f"/v1/tables/{table}/http/try"
    body = {"url": URL, "row_id": row}
    mine = workspace_id(db)
    limits.waiting[mine] = limits.EACH_WORKSPACE
    assert client.post(path, json=body).status_code == 429 and not web.sent
    limits.waiting[mine] = 0
    limits.waiting["others"] = limits.EVERYONE
    assert client.post(path, json=body).status_code == 429
    del limits.waiting["others"]
    for _ in range(limits.EACH_WORKSPACE + 1):
        assert client.post(path, json=body).status_code == 200
    assert limits.waiting[mine] == 0


def test_test_mode_sends_nothing(client, db, web):
    table = imported(client)
    row = client.get(f"/v1/tables/{table}").json()["rows"][0]["id"]
    db.scalar(select(Workspace)).test_mode = True
    db.flush()
    add(client, table, cost="1")
    done = run(client, db, table)
    assert done["done"] == 1 and float(done["spent"]) == 0
    tried = client.post(
        f"/v1/tables/{table}/http/try", json={"url": URL, "row_id": row}
    )
    assert tried.status_code == 409 and not web.sent


def test_edit_and_recipe_round_trip(client, db, web):
    table = imported(client)
    made = add(client, table, cost="0.01").json()
    path = f"/v1/tables/{table}/http/{made['id']}"
    changed = {"name": "staff", "url": URL + "&v=2", "path": "company"}
    assert client.put(path, json={**changed, "name": "other"}).status_code == 422
    assert client.put(path, json=changed).json()["spec"]["path"] == "company"
    text = client.get(f"/v1/tables/{table}/recipe").text
    other = client.post(
        "/v1/tables", json={"name": "B", "row_key_field": "domain", "fields": []}
    ).json()["table_id"]
    copied = client.post(f"/v1/tables/{other}/recipe", json={"yaml_text": text})
    assert copied.status_code == 201, copied.text
    assert client.get(f"/v1/tables/{other}/recipe").text == text


def test_keys_stay_in_their_workspace(client, db, web, people):  # noqa: F811
    def call(method, path, who, **kw):
        return client.request(method, "/v1" + path, headers=who, **kw)

    body = {"host": "api.acme.com", "key": KEY}
    for who in ("member", "member key"):
        saved = call("PUT", "/http-keys/acme", people[who], json=body)
        assert saved.status_code == 403
    assert call("PUT", "/http-keys/acme", people["owner key"], json=body).is_success
    _, stranger = account(db, "stranger")
    assert call("GET", "/http-keys", stranger).json() == []
    assert call("DELETE", "/http-keys/acme", stranger).status_code == 404
    new = {"name": "T", "row_key_field": "domain", "fields": []}
    column = {
        "name": "staff",
        "url": URL,
        "headers": {"X-Api-Key": "{{secret.acme}}"},
    }
    for who, status in ((stranger, 422), (people["owner"], 201)):
        table = call("POST", "/tables", who, json=new).json()["table_id"]
        made = call("POST", f"/tables/{table}/http", who, json=column)
        assert made.status_code == status, made.text
    # The same name in another workspace is another key.
    other = {**body, "key": "stranger-key-9999"}
    assert call("PUT", "/http-keys/acme", stranger, json=other).is_success
    listed = call("GET", "/http-keys", people["owner"]).json()
    assert [k["masked"] for k in listed] == ["****1234"]


def test_agents_cannot_set_up_requests():
    from fastapi import HTTPException

    people_only(({"role": "member"}, "session"))
    for kind in ("access", "agent"):  # Scripts and agents use access keys too.
        with pytest.raises(HTTPException):
            people_only(({"role": "owner"}, kind))


def test_only_owners_decide_where_a_saved_key_is_used(client, db, web, people):  # noqa: F811
    def call(who, verb, path, **json):
        return client.request(verb, "/v1" + path, json=json, headers=people[who])

    made = client.post(
        "/tables/import",
        json={
            "csv_text": "domain\nexample.org\n",
            "mapping": {"domain": "domain"},
            "row_key_field": "domain",
        },
        headers=people["member"],
    ).json()
    path = f"/tables/{made['table_id']}"
    assert call("owner", "PUT", "/http-keys/acme", host="api.acme.com", key=KEY).is_success
    row = call("owner", "GET", path).json()["rows"][0]["id"]
    keyed = [
        {"url": URL, "headers": {"X-Key": "{{secret.acme}}"}},
        {"url": URL + "&k={{ secret.acme }}"},
        {"url": URL, "method": "POST", "body": {"a": [{"b": "{{secret.acme}}"}]}},
    ]
    for request in keyed:
        for who, status in (("member", 403), ("owner key", 403), ("owner", 200)):
            tried = call(who, "POST", path + "/http/try", **request, row_id=row)
            assert tried.status_code == status, tried.text
        assert call("member", "POST", path + "/http", name="x", **request).status_code == 403
    # Without a saved key, a member can do it.
    plain = call("member", "POST", path + "/http", name="staff", url=URL)
    assert plain.status_code == 201, plain.text
    column = f"{path}/http/{plain.json()['id']}"
    for who, status in (("member", 403), ("owner", 200)):
        changed = call(who, "PUT", column, name="staff", **keyed[0])
        assert changed.status_code == status
    recipe = client.get("/v1" + path + "/recipe", headers=people["owner"]).text
    for who, status in (("member", 403), ("owner", 201)):
        other = client.post(
            "/tables/import",
            json={
                "csv_text": "domain\nexample.org\n",
                "mapping": {"domain": "domain"},
                "row_key_field": "domain",
            },
            headers=people[who],
        ).json()["table_id"]
        moved = call(who, "POST", f"/tables/{other}/recipe", yaml_text=recipe)
        assert moved.status_code == status, moved.text


def test_only_a_signed_in_owner_sees_what_is_asked(client, db, web, people):  # noqa: F811
    table = client.post(
        "/tables/import",
        json={
            "csv_text": "domain\nexample.org\n",
            "mapping": {"domain": "domain"},
            "row_key_field": "domain",
        },
        headers=people["owner"],
    ).json()["table_id"]
    path = f"/v1/tables/{table}"
    rule = {"name": "size", "source": "input", "prompt": "Size", "input_field": "domain"}
    hidden_address = URL.replace("companies", "hook-8f2c91")
    for kind, body in (("research", rule), ("http", {"name": "x", "url": hidden_address})):
        made = client.post(f"{path}/{kind}", json=body, headers=people["owner"])
        assert made.status_code == 201, made.text
    for who, sees in (
        ("owner", True),
        ("owner key", False),
        ("member", False),
        ("member key", False),
    ):
        listed = client.get(path + "/columns", headers=people[who])
        plain, asked = listed.json()
        assert plain["definition"] and asked["source"] == "http"
        assert bool(asked["definition"]) == sees
        recipe = client.get(path + "/recipe", headers=people[who])
        assert recipe.status_code == (200 if sees else 403)
        assert ("hook-8f2c91" in listed.text + recipe.text) == sees


def test_paths_conversion_and_rename():
    reply = {"a": [{"b": 0}, {"b": False}], "c": {"0": "x"}}
    assert pick(reply, "a[0].b") == 0 and pick(reply, "a.1.b") is False
    assert pick(reply, "c.0") == "x" and pick(reply, "a[9].b") is None
    assert pick(reply, "") is reply and pick(reply, "a.b") is None
    assert convert("Yes", "bool") is True and convert("maybe", "bool") is None
    assert convert("2026-01-05T10:00:00Z", "date") == "2026-01-05"
    assert convert({"a": 1}, "string") == '{"a": 1}'
    old = {"url": "https://a.co/{{x}}/{{secret.x}}/{{xy}}", "body": ["{{ x }}", 1]}
    assert renamed(old, "x", "z") == {
        "url": "https://a.co/{{z}}/{{secret.x}}/{{xy}}",
        "body": ["{{z}}", 1],
    }
