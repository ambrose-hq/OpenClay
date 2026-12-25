import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text
from test_reasoning import setup
from test_research import run
from test_scenarios import preview

from shared.models import CellRun, Column, Evidence, Job, Row, Table


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv("OPENCLAY_ENCRYPTION_KEY", Fernet.generate_key().decode())


def test_hosted_requires_token_on_data_routes(client, hosted):
    for url in ["/tables", "/keys", "/runs/1", "/scenarios/1", "/v1/me"]:
        assert client.get(url).status_code == 401
        assert (
            client.get(url, headers={"Authorization": "Bearer bad"}).status_code == 401
        )
    assert client.post("/csv/headers", json={"csv_text": "abc"}).status_code == 401
    assert client.get("/health").is_success


def test_workspace_migration(db):
    missing = db.scalars(
        text("""
        SELECT table_name FROM information_schema.tables t
        WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'
        AND table_name NOT IN ('alembic_version','users','workspaces','sign_in_links','oauth_clients','customer_invites','invite_requests')
        AND NOT EXISTS (
          SELECT FROM information_schema.columns c
          WHERE c.table_schema=t.table_schema AND c.table_name=t.table_name
          AND column_name='workspace_id' AND is_nullable='NO'
        )
    """)
    ).all()
    assert missing == []


def account(db, name, role="owner"):
    from shared.auth import issue_token
    from shared.models import Membership, User, Workspace

    workspace = Workspace(name=name)
    user = User(email=f"{name}@example.org")
    db.add_all([user, workspace])
    db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=user.id, role=role))
    db.flush()
    token = issue_token(db, workspace.id, user.id, kind="session")
    db.commit()
    return workspace.id, {"Authorization": f"Bearer {token}"}


def test_workspace_isolation(client, db, hosted):
    first, alice = account(db, "alice")
    second, bob = account(db, "bob")
    client.headers.update(alice)
    me = client.get("/v1/me").json()
    assert me["workspace_id"] == first and me["role"] == "owner"
    assert me["user"]["email"] == "alice@example.org"
    t, _, col, _ = setup(client)
    assert run(client, db, t)["done"] == 2
    scenario = preview(client, t)
    table = client.get(f"/tables/{t}").json()
    row = table["rows"][0]["id"]
    rid = table["run"]["id"]
    key = client.post(
        "/keys", json={"provider": "openai", "key": "alice-private"}
    ).json()
    client.headers.update(bob)
    assert client.get("/tables").json() == []
    assert client.get("/keys").json() == []
    for url in [
        f"/tables/{t}",
        f"/tables/{t}/export",
        f"/runs/{rid}",
        f"/scenarios/{scenario['id']}",
    ]:
        assert client.get(url).status_code == 404
    assert client.get(f"/tables/{t}/cells/{row}/{col['id']}").json() == []
    assert client.post(
        f"/tables/{t}/runs", json={"budget": 0, "cell_budget": 0}
    ).status_code in (404, 422)
    assert client.post(f"/scenarios/{scenario['id']}/apply", json={}).status_code == 404
    assert (
        client.patch(f"/tables/{t}/rows/{row}", json={"tags": ["bad"]}).status_code
        == 404
    )
    assert (
        client.delete(f"/tables/{t}", params={"confirm": table["name"]}).status_code
        == 404
    )
    assert client.delete(f"/keys/{key['id']}").status_code == 404
    assert client.post(
        "/keys", json={"provider": "openai", "key": "bob-private"}
    ).is_success
    other, *_ = setup(client)
    assert run(client, db, other)["done"] == 2
    assert client.get(f"/tables/{other}/export").is_success
    assert client.get("/tables").json() == [{"id": other, "name": table["name"]}]
    for model in (Table, Row, Column, Job, CellRun, Evidence):
        assert set(db.scalars(select(model.workspace_id))) == {first, second}
    client.headers.update(alice)
    assert client.get("/keys").json() == [key]
    assert client.get(f"/tables/{other}").status_code == 404
    assert client.get(f"/tables/{t}").json() == table


def test_masked_revocable_keys(client, db, hosted):
    wid, owner = account(db, "owner")
    _, member = account(db, "member", "member")
    path = "/v1/access-keys"
    assert client.post(path, headers=member, json={"name": "no"}).status_code == 403
    created = client.post(path, headers=owner, json={"name": "integration"})
    assert created.status_code == 201
    key = created.json()
    headers = {"Authorization": "Bearer " + key["token"]}
    assert client.get("/v1/me", headers=headers).json()["workspace_id"] == wid
    assert client.get("/tables", headers=headers).is_success
    listed = client.get(path, headers=owner)
    assert key["token"] not in listed.text
    assert listed.json()[0]["masked"].endswith(key["token"][-4:])
    assert client.delete(f"{path}/{key['id']}", headers=owner).status_code == 204
    assert client.get("/v1/me", headers=headers).status_code == 401


def test_hosted_apply_undo_and_provider_cache(client, db, hosted):
    from shared.provider_runtime import Result, cached
    from shared.workspaces import workspace_scope

    first, alice = account(db, "cache-a")
    second, bob = account(db, "cache-b")
    for wid, headers in [(first, alice), (second, bob)]:
        client.headers.update(headers)
        t, *_ = setup(client)
        run(client, db, t)
        draft = preview(client, t)
        url = f"/scenarios/{draft['id']}"
        assert client.post(url + "/apply", json={}).is_success
        assert client.post(url + "/undo").is_success
        with workspace_scope(db, wid):

            def request(wid=wid):
                return cached(
                    db, "public", "lookup", {}, "same", lambda: Result({"private": wid})
                )

            assert not request().hit
            hit = request()
            assert hit.hit and hit.data == {"private": wid}


def test_credential_lifecycle(client, db, hosted):
    from datetime import UTC, datetime, timedelta

    from shared.auth import digest
    from shared.models import AccessKey, Membership

    wid, owner = account(db, "lifecycle")
    token = owner["Authorization"].split()[1]
    key = db.scalar(select(AccessKey).filter_by(digest=digest(token)))
    assert key.digest != token and key.suffix == token[-4:]
    key.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert client.get("/tables", headers=owner).status_code == 401
    key.expires_at = datetime.now(UTC) + timedelta(minutes=1)
    db.flush()
    assert client.get("/tables", headers=owner).is_success
    db.delete(db.get(Membership, (wid, key.user_id)))
    db.flush()
    assert client.get("/tables", headers=owner).status_code == 401


def test_existing_data_survives_workspace_migration(db):
    from uuid import uuid4

    from alembic import command
    from alembic.config import Config

    schema = "upgrade_" + uuid4().hex
    connection = db.connection()
    connection.execute(text(f"CREATE SCHEMA {schema}"))
    connection.execute(text(f"SET LOCAL search_path TO {schema}"))
    config = Config("alembic.ini")
    config.attributes["connection"] = connection
    command.upgrade(config, "0007")
    connection.execute(
        text("""
        INSERT INTO tables (name,row_key_field,key_type,input_fields)
        VALUES ('legacy','domain','text','["domain"]')
    """)
    )
    connection.execute(
        text("""
        INSERT INTO rows(table_id,row_key,inputs,segment_tags)
        VALUES (1,'legacy.org','{}','[]')
    """)
    )
    command.upgrade(config, "head")
    assert connection.execute(text("SELECT workspace_id, row_key FROM rows")).one() == (
        1,
        "legacy.org",
    )
    assert connection.execute(text("SELECT workspace_id, name FROM tables")).one() == (
        1,
        "legacy",
    )
    command.downgrade(config, "0007")
    assert connection.scalar(text("SELECT row_key FROM rows")) == "legacy.org"


def test_export_cannot_use_cached_table_from_another_workspace(client, db, hosted):
    _, alice = account(db, "export-a")
    _, bob = account(db, "export-b")
    client.headers.update(alice)
    t, *_ = setup(client)
    cached_table = db.get(Table, t)
    assert cached_table.name == "Imported table"
    client.headers.update(bob)
    assert client.get(f"/tables/{t}/export").status_code == 404


def test_worker_uses_its_own_workspace_for_receipts(client, db, hosted, monkeypatch):
    from decimal import Decimal

    from test_research import add, imported

    from shared.credentials import credential, reveal
    from shared.models import Receipt
    from shared.provider_runtime import Result
    from shared.providers import Providers

    monkeypatch.setenv("OPENCLAY_PRICES", '{"pdl":0.10}')
    seen = []

    def company(provider, domain):
        seen.append(reveal(credential(provider.db, "pdl")))
        return Result({"match": True, "employee_count": 123}, Decimal("0.1"))

    monkeypatch.setattr(Providers, "company", company)
    expected = set()
    for name in ("worker-a", "worker-b"):
        wid, headers = account(db, name)
        expected.add(wid)
        client.headers.update(headers)
        assert client.post("/keys", json={"provider": "pdl", "key": name}).is_success
        t = imported(client)
        assert add(client, t, source="pdl").is_success
        assert run(client, db, t)["done"] == 1
    assert seen == ["worker-a", "worker-b"]
    assert set(db.scalars(select(Receipt.workspace_id))) == expected


def test_one_customers_long_run_does_not_hold_up_another(
    client, db, hosted, monkeypatch
):
    from itertools import cycle

    from worker.engine import work_one

    def start(headers, rows):
        client.headers.update(headers)
        csv = "domain,size\n" + "".join(f"firm{i}.com,{i}\n" for i in range(rows))
        body = {
            "csv_text": csv,
            "mapping": {"domain": "domain", "size": "size"},
            "row_key_field": "domain",
        }
        table = client.post("/tables/import", json=body).json()["table_id"]
        body = {"name": "headcount", "source": "input", "input_field": "size"}
        body |= {"prompt": "Employee count", "value_type": "number"}
        assert client.post(f"/tables/{table}/research", json=body).status_code == 201
        limits = {"budget": "1", "cell_budget": "0.1"}
        response = client.post(f"/tables/{table}/runs", json=limits)
        assert response.status_code == 201, response.text
        return f"/runs/{response.json()['id']}"

    alice, bob = account(db, "alice")[1], account(db, "bob")[1]
    long, short = start(alice, 20), start(bob, 1)
    monkeypatch.setattr("worker.engine.random.random", cycle([0, 1, 1, 0]).__next__)
    assert work_one(db) and work_one(db)
    assert client.get(short).json()["status"] == "completed"
    client.headers.update(alice)
    assert client.get(long).json()["done"] == 1
    # With nobody else waiting, the rest of the long run gets every turn.
    for _ in range(19):
        assert work_one(db)
    assert client.get(long).json()["status"] == "completed"
