import csv
import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from api.main import app
from shared.db import get_session
from shared.hashing import content_hash
from shared.models import CellRun, ReasoningColumn, RecipeVersion, Row, Table


@pytest.fixture
def client(db):
    app.dependency_overrides[get_session] = lambda: db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_session)


def payload(rows):
    return {
        "name": "Companies",
        "csv_text": "\ufeffCompany,Site\r\n" + rows,
        "mapping": {"Site": "domain", "Company": "name"},
        "row_key_field": "domain",
    }


def test_import_5000_and_repeat(client, db):
    data = payload(
        "".join(f"Company {i},https://www.Example{i}.org/foo\n" for i in range(5000))
    )
    response = client.post("/tables/import", json=data)
    assert response.status_code == 200
    table_id = response.json()["table_id"]
    assert response.json()["inserted"] == 5000
    again = client.post(f"/tables/{table_id}/import", json=data).json()
    assert again["inserted"] == 0
    assert again["duplicate_lines"] == list(range(2, 5002))
    assert again["invalid_rows"] == []
    assert (
        db.scalar(select(func.count()).select_from(Row).where(Row.table_id == table_id))
        == 5000
    )
    exported = client.get(f"/tables/{table_id}/export")
    records = list(csv.reader(io.StringIO(exported.text)))
    assert len(records) == 5001
    assert records[0] == ["domain", "name"]
    assert records[-1] == ["https://www.Example4999.org/foo", "Company 4999"]


def test_domains_invalid_records_and_latest_value(client, db):
    data = payload(
        '"Stripe, Inc.",https://www.Stripe.com/\nOther,stripe.com\nEmpty,\n'
        "Bad,not a domain\nShort\n=Formula,EXAMPLE.org:443/path?q=1\n"
    )
    summary = client.post("/tables/import", json=data).json()
    table_id = summary["table_id"]
    assert summary["inserted"] == 2
    assert summary["duplicate_lines"] == [3]
    assert [r["line"] for r in summary["invalid_rows"]] == [4, 5, 6]
    row = db.scalar(select(Row).filter_by(table_id=table_id, row_key="stripe.com"))
    assert row.inputs["name"] == "Stripe, Inc."
    spec = RecipeVersion(spec={"formula": "size >= 50"})
    db.add(spec)
    db.flush()
    column = ReasoningColumn(
        table_id=table_id, name="Fit", recipe_version_hash=spec.content_hash
    )
    db.add(column)
    db.flush()
    for value in (False, True):
        db.add(
            CellRun(
                table_id=table_id,
                column_id=column.id,
                row_id=row.id,
                mode="formula",
                cost=0,
                value=value,
                input_hash=content_hash(value),
                recipe_version_hash=spec.content_hash,
            )
        )
        db.flush()
    export = client.get(f"/tables/{table_id}/export")
    assert export.headers["content-type"].startswith("text/csv")
    assert list(csv.reader(io.StringIO(export.text))) == [
        ["domain", "name", "Fit"],
        ["https://www.Stripe.com/", "Stripe, Inc.", "true"],
        ["EXAMPLE.org:443/path?q=1", "'=Formula", ""],
    ]


def test_text_keys_and_schema_checks(client):
    data = payload("a,Acme\nb,acme\n")
    data["key_type"] = "text"
    response = client.post("/tables/import", json=data).json()
    assert response["inserted"] == 2
    table_id = response["table_id"]
    data["key_type"] = "domain"
    assert client.post(f"/tables/{table_id}/import", json=data).status_code == 422
    assert client.get("/tables/-1/export").status_code == 404
    assert client.post("/tables/-1/import", json=data).status_code == 404


@pytest.mark.parametrize(
    "bad",
    [
        {"mapping": {"Missing": "domain"}},
        {"mapping": {"Site": "domain", "Company": "domain"}},
        {"row_key_field": "unknown"},
        {"csv_text": "Site,Company,Site\na,b,c\n"},
        {"csv_text": 'Site,Company\na.org,b\n"unclosed'},
    ],
)
def test_bad_csv_is_atomic(client, db, bad):
    count = select(func.count()).select_from(Table)
    before = db.scalar(count)
    assert (
        client.post("/tables/import", json=payload("a,b.org\n") | bad).status_code
        == 422
    )
    assert db.scalar(count) == before


def test_append_with_overlapping_domains_and_different_headers(client):
    created = client.post("/tables/import", json=payload("First,example.org\n")).json()
    table_id = created["table_id"]
    upload = {
        "mapping": {"Org": "name", "Web": "domain"},
        "row_key_field": "domain",
        "csv_text": 'Web,Org,Ignored\nHTTPS://WWW.EXAMPLE.ORG/path,Replace,no\nnew.org,"A\nB",x\n',
    }
    result = client.post(f"/tables/{table_id}/import", json=upload).json()
    assert result["duplicate_lines"] == [2]
    assert result["inserted"] == 1
    export = client.get(f"/tables/{table_id}/export")
    assert list(csv.reader(io.StringIO(export.text))) == [
        ["domain", "name"],
        ["example.org", "First"],
        ["new.org", "A\nB"],
    ]
