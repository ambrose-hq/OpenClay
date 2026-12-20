import pytest
from sqlalchemy import select
from test_workspaces import account

from shared.models import Run, Table, Workspace

PATH = "/v1/import/clay"
EXPORT = '\ufeffCompany Domain,Full Name,Research,Research,\r\nexample.org,"Doe, Jane","line 1\nline 2",007,\r\nexample.org,Alex,=FORMULA,009,hello\r\n'


def test_clay_preserves_people_duplicate_headers_and_text(client, db):
    body = {"csv_text": EXPORT, "name": "Imported list"}
    preview = client.post(PATH + "/preview", json=body)
    assert preview.is_success, preview.text
    data = preview.json()
    assert len(data["fields"]) == 6 and data["rows"] == 2
    assert data["fields"][:4] == [
        "Company Domain",
        "Full Name",
        "Research",
        "Research (2)",
    ]
    assert not db.scalar(select(Table.id))
    result = client.post(PATH, json=body)
    assert result.status_code == 201, result.text
    path = "/v1/tables/" + str(result.json()["table_id"])
    grid = client.get(path).json()
    assert len(grid["rows"]) == 2 and grid["fields"] == data["fields"]
    first = grid["rows"][0]["inputs"]
    assert (
        first["Full Name"] == "Doe, Jane"
        and first["Research"] == "line 1\nline 2"
        and first["Research (2)"] == "007"
    )
    assert grid["rows"][1]["inputs"]["Research"] == "=FORMULA"
    assert "'=FORMULA" in client.get(path + "/export").text
    assert not db.scalar(select(Run.id))


def test_chosen_key_duplicate_reporting_and_isolation(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    a, alice = account(db, "alice")
    _, bob = account(db, "bob")
    db.get(Workspace, a).test_mode = True
    db.commit()
    body = {
        "csv_text": "Row ID,Website\n1,https://a.example.org\n1,another\n2,b.example.org",
        "key_field": "Row ID",
    }
    response = client.post(PATH, json=body, headers=alice)
    assert response.is_success, response.text
    r = response.json()
    assert r["inserted"] == 2 and r["duplicate_lines"] == [3]
    assert client.get(f"/v1/tables/{r['table_id']}", headers=bob).status_code == 404


@pytest.mark.parametrize("text", ["a,b\n", "a,b\n1\n", 'a,b\n"broken,2', "x,y\n1,\x00"])
def test_invalid_export_rejected_before_write(client, db, text):
    assert client.post(PATH, json={"csv_text": text}).status_code == 422
    assert not db.scalar(select(Table.id))


def test_clay_company_domain_waterfall_and_contacts(client, db, monkeypatch):
    from test_contacts import add
    from test_research import run
    from test_waterfalls import column

    from shared.models import Job
    from shared.provider_runtime import Result
    from shared.sandbox import Synthetic

    db.get(Workspace, 1).test_mode = True
    db.commit()
    field = "Company Domain"
    raw = "https://WWW.A.Example.org:443/about"
    csv_text = f"{field},Name\n{raw},A\nwww.x.com,B\nnot a domain,C\n"
    t = client.post(PATH, json={"csv_text": csv_text}).json()["table_id"]
    order = ["apollo", "hunter", "pdl", "web"]
    assert column(client, t, input_field=field, waterfall=order).is_success
    assert add(client, t, input_field=field, providers=["hunter"]).is_success
    seen = []
    company = Synthetic.company
    contacts = Synthetic.hunter_contacts

    def miss(self, provider, domain):
        seen.append((provider, domain))
        return Result({"match": False})

    def match(self, domain):
        seen.append(("pdl", domain))
        return company(self, domain)

    def people(self, domain, role, limit):
        seen.append(("contacts", domain))
        return contacts(self, domain, role, limit)

    monkeypatch.setattr(Synthetic, "enrich", miss)
    monkeypatch.setattr(Synthetic, "company", match)
    monkeypatch.setattr(Synthetic, "hunter_contacts", people)
    monkeypatch.setattr(
        Synthetic, "search", lambda *_: pytest.fail("invalid domain reached web")
    )
    report = run(client, db, t)
    assert sorted(seen) == sorted(
        (provider, domain)
        for domain in ("a.example.org", "x.com")
        for provider in ("apollo", "hunter", "pdl", "contacts")
    )
    assert sorted(db.scalars(select(Job.status))) == ["done"] * 4 + ["unsupported"] * 2
    assert float(report["spent"]) == 0
    rows = client.get(f"/v1/tables/{t}").json()["rows"]
    assert rows[0]["inputs"][field] == raw
