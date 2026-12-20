from decimal import Decimal

from test_workspaces import account

from shared.models import Workspace
from shared.provider_runtime import Result
from shared.providers import Providers

PATH = "/v1/company-search"
SEARCH = {
    "industry": "software",
    "location": "London",
    "employees_min": 20,
    "employees_max": 200,
    "funding_min": 10000,
    "limit": 3,
}


def test_preview_then_create_and_append(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_PRICES", '{"apollo.search":0.5}')
    seen = []

    def companies(self, filters):
        seen.append(filters)
        return Result(
            {
                "companies": [
                    {"domain": "www.example.org", "name": "A"},
                    {"domain": "example.org", "name": "B"},
                    {"domain": "!"},
                ]
            },
            Decimal("0.5"),
        )

    monkeypatch.setattr(Providers, "companies", companies)
    estimate = client.post(PATH + "/preview", json=SEARCH)
    assert estimate.is_success and not seen
    assert Decimal(estimate.json()["max_cost"]) == Decimal("0.50")
    body = {
        "search": SEARCH,
        "preview_id": estimate.json()["preview_id"],
        "budget": 1,
        "name": "Prospects",
    }
    assert client.post(PATH, json={**body, "budget": 0}).status_code == 409
    assert (
        client.post(PATH, json={**body, "search": {**SEARCH, "limit": 2}}).status_code
        == 409
    )
    assert not seen
    result = client.post(PATH, json=body)
    assert result.status_code == 201, result.text
    data = result.json()
    assert data["inserted"] == 1 and data["skipped"] == 2 and float(data["cost"]) == 0.5
    assert seen[0]["organization_num_employees_ranges"] == ["20,200"]
    table = client.get("/v1/tables/" + str(data["table_id"])).json()
    assert table["rows"][0]["inputs"]["domain"] == "example.org"
    assert (
        client.post(PATH, json={**body, "table_id": data["table_id"]}).json()[
            "inserted"
        ]
        == 0
    )


def test_company_search_simulated_isolated(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.delenv("OPENCLAY_PRICES", raising=False)
    wid, a = account(db, "a")
    _, b = account(db, "b")
    db.get(Workspace, wid).test_mode = True
    db.commit()
    client.headers.update(a)
    assert (
        client.post(
            PATH + "/preview", json={"employees_min": 50, "employees_max": 10}
        ).status_code
        == 422
    )
    p = client.post(PATH + "/preview", json=SEARCH).json()
    body = {"search": SEARCH, "preview_id": p["preview_id"], "budget": 0}
    r = client.post(PATH, json=body).json()
    assert r["inserted"] == 3 and float(r["cost"]) == 0
    assert client.get("/v1/tables", headers=b).json() == []
    assert (
        client.post(
            PATH, headers=b, json={**body, "table_id": r["table_id"]}
        ).status_code
        == 404
    )
