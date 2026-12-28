import csv
import io

import pytest
from sqlalchemy import func, select

from shared.hashing import content_hash
from shared.models import CellRun, ReasoningColumn, RecipeVersion, Row, Table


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


def headers(client, text):
    return client.post("/csv/headers", json={"csv_text": text}).json()


def inputs(db, table_id):
    query = select(Row.inputs).where(Row.table_id == table_id).order_by(Row.id)
    return list(db.scalars(query))


@pytest.mark.parametrize("separator", [";", "\t"])
def test_reads_other_separators(client, db, separator):
    text = (
        '\ufeff"Company";Revenue;Site\r\n'
        "Acme, Inc.;1,5;acme.example\r\n"
        '"Two; ""lines""\r\nhere";2;two.example\r\n'
        "\r\n"
    ).replace(";", separator)
    names = headers(client, text)
    assert names == ["Company", "Revenue", "Site"]
    data = {"csv_text": text, "mapping": {n: n.lower() for n in names}}
    report = client.post("/tables/import", json=data | {"row_key_field": "site"})
    assert report.json()["inserted"] == 2
    assert inputs(db, report.json()["table_id"]) == [
        {"company": "Acme, Inc.", "revenue": "1,5", "site": "acme.example"},
        {
            "company": f'Two{separator} "lines"\r\nhere',
            "revenue": "2",
            "site": "two.example",
        },
    ]


@pytest.mark.parametrize("good", [2, 20])
def test_reports_a_bad_line_in_a_file_with_semicolons(client, good):
    rows = "".join(f"Company {i};c{i}.example\n" for i in range(good))
    text = "Company;Site\n" + rows + "Short\n"
    assert headers(client, text) == ["Company", "Site"]
    data = payload("") | {"csv_text": text}
    report = client.post("/tables/import", json=data).json()
    assert report["inserted"] == good
    assert [r["line"] for r in report["invalid_rows"]] == [good + 2]


@pytest.mark.parametrize(
    "text, names",
    [
        # Commas win, whatever else is in the header or the values.
        ("Name;legal,Site;web\nA;b,a.example\nC;d,c.example\n", 2),
        ('"Name;legal",Site\n"A;b",a.example\n', 2),
        ("Name\tlegal,Site\nA\tb,a.example\n", 2),
        # One column, with a semicolon or a tab in its header.
        ("Name; legal\nAcme\nOther\n", 1),
        ("Name; legal\nAcme; Inc\nOther\nThird\n", 1),
        ("Name; legal\nA; b\nC\nE; f; g\nD; e\n", 1),
        ('"Name;legal"\nA;b\nC;d\n', 1),
        ("Name\tlegal\nAcme\n", 1),
        # Nothing to compare the header with.
        ("Name;legal\n", 1),
    ],
)
def test_files_that_only_contain_a_semicolon_stay_the_same(client, db, text, names):
    expected = list(csv.reader(io.StringIO(text)))
    header = headers(client, text)
    assert header == expected[0] and len(header) == names
    data = {
        "csv_text": text,
        "mapping": {name: name for name in header},
        "row_key_field": header[0],
        "key_type": "text",
    }
    report = client.post("/tables/import", json=data).json()
    assert report["invalid_rows"] == []
    assert inputs(db, report["table_id"]) == [
        dict(zip(header, record)) for record in expected[1:]
    ]


def test_headers_and_import_read_old_line_breaks_the_same_way(client):
    text = "Company,Site\rAcme,acme.example\r"
    assert headers(client, text) == ["Company", "Site"]
    report = client.post("/tables/import", json=payload("") | {"csv_text": text})
    assert report.json()["inserted"] == 1


def test_no_table_when_no_row_can_be_added(client, db):
    count = select(func.count()).select_from(Table)
    before = db.scalar(count)
    data = payload("".join(f"Company {i},none\n" for i in range(7)) + "Short\nBlank,\n")
    response = client.post("/tables/import", json=data)
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "No table was made, because no row could be added."
        " 7 rows: invalid domain (lines 2, 3, 4, 5, 6 and more)."
        " 1 row: invalid field count or character (line 9)."
        " 1 row: missing or oversized key (line 10)."
    )
    assert db.scalar(count) == before


def test_empty_imports_that_still_work(client):
    created = client.post("/tables/import", json=payload(""))
    assert created.json()["inserted"] == 0
    # Adding to a table reports the lines, as the table is already there.
    path = f"/tables/{created.json()['table_id']}/import"
    added = client.post(path, json=payload("Bad,none\n"))
    assert added.status_code == 200
    assert [r["line"] for r in added.json()["invalid_rows"]] == [2]
