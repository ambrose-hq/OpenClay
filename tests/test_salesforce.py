import json
import re

import httpx
import pytest

from integrations.salesforce import Salesforce, SalesforceError, push

ORG = "https://acme-dev.my.salesforce.com"
GRID = {
    "columns": [
        {"id": 1, "name": "employees", "kind": "research"},
        {"id": 2, "name": "fit", "kind": "reasoning"},
    ],
    "rows": [
        {"inputs": {"domain": "acme.com"}, "values": {"1": 450, "2": True}},
        {"inputs": {"domain": "beta.io"}, "values": {"1": 12, "2": False}},
        {"inputs": {"domain": "gamma.org"}, "values": {"1": 900, "2": True}},
        {"inputs": {"domain": "x' OR Name != '"}, "values": {"1": 1, "2": True}},
    ],
}


class FakeOrg:
    def __init__(self, accounts, page_size=100):
        self.accounts = {a["Id"]: dict(a) for a in accounts}
        self.page_size = page_size
        self.queries = []

    def __call__(self, request):
        assert request.headers["authorization"] == "Bearer sf-test"
        path = request.url.path.removeprefix("/services/data/v61.0")
        if path == "/query" or path.startswith("/query/"):
            if path == "/query":
                soql = request.url.params["q"]
                self.queries.append(soql)
                needles = re.findall(r"LIKE '%([^%']+)%'", soql)
                hits = [
                    {"Id": a["Id"], "Website": a.get("Website")}
                    for a in self.accounts.values()
                    if any(n in (a.get("Website") or "").lower() for n in needles)  # SOQL LIKE ignores case
                ]
                self.pending = hits
            page, self.pending = self.pending[: self.page_size], self.pending[self.page_size :]
            body = {"records": page, "done": not self.pending}
            if self.pending:
                body["nextRecordsUrl"] = "/services/data/v61.0/query/01gNEXT"
            return httpx.Response(200, json=body)
        if path == "/composite/sobjects":
            records = json.loads(request.content)["records"]
            assert len(records) <= 200
            out = []
            for r in records:
                fields = {k: v for k, v in r.items() if k != "attributes"}
                if request.method == "PATCH":
                    self.accounts[r["Id"]].update(fields)
                    out.append({"id": r["Id"], "success": True})
                else:
                    new = f"001NEW{len(self.accounts)}"
                    self.accounts[new] = {"Id": new, **fields}
                    out.append({"id": new, "success": True})
            return httpx.Response(200, json=out)
        return httpx.Response(404, json=[])


def org(fake):
    return Salesforce(ORG, "sf-test", transport=httpx.MockTransport(fake))


def test_matches_websites_updates_without_renaming_and_creates_the_rest():
    fake = FakeOrg([
        {"Id": "001A", "Name": "Acme Corp", "Website": "https://www.Acme.com/"},
        {"Id": "001B", "Name": "Not Acme", "Website": "notacme.com"},
    ])
    result = push(org(fake), GRID, {"employees": "NumberOfEmployees"})
    assert result == {"updated": 1, "created": 2, "failed": []}
    assert fake.accounts["001A"] == {
        "Id": "001A", "Name": "Acme Corp", "Website": "https://www.Acme.com/",
        "NumberOfEmployees": 450,
    }
    assert "NumberOfEmployees" not in fake.accounts["001B"]
    names = sorted(a["Name"] for a in fake.accounts.values())
    assert names == ["Acme Corp", "Not Acme", "beta.io", "gamma.org"]
    # The malformed domain never reaches the query.
    assert all("Name !=" not in q for q in fake.queries)
    # Pushing again creates nothing new.
    assert push(org(fake), GRID, {"employees": "NumberOfEmployees"})["created"] == 0


@pytest.mark.parametrize("blank", [{}, {"1": None}, {"1": ""}, {"1": []}])
def test_a_missing_answer_never_clears_the_customers_value(blank):
    fake = FakeOrg([{"Id": "001A", "Name": "Acme", "Website": "acme.com", "NumberOfEmployees": 300}])
    grid = {**GRID, "rows": [{"inputs": {"domain": "acme.com"}, "values": {**blank, "2": False}}]}
    mapping = {"employees": "NumberOfEmployees"}
    assert push(org(fake), grid, {**mapping, "fit": "OpenClay_Fit__c"})["updated"] == 1
    assert fake.accounts["001A"]["NumberOfEmployees"] == 300
    assert fake.accounts["001A"]["OpenClay_Fit__c"] is False
    assert push(org(fake), grid, mapping)["updated"] == 0


def test_only_filter_and_pagination():
    accounts = [{"Id": f"001{i}", "Name": "n", "Website": "gamma.org"} for i in range(3)]
    fake = FakeOrg(accounts, page_size=1)
    result = push(org(fake), GRID, {"fit": "OpenClay_Fit__c"}, only="fit")
    assert result["updated"] == 1 and result["created"] == 1
    assert sum(a.get("OpenClay_Fit__c") is True for a in fake.accounts.values()) == 2


def test_rejects_bad_org_urls_fields_and_reports_errors():
    for url in ["http://acme.my.salesforce.com", "https://evil.example", None]:
        with pytest.raises(SalesforceError):
            Salesforce(url, "sf-test")
    with pytest.raises(SalesforceError, match="Invalid field names"):
        push(org(FakeOrg([])), GRID, {"employees": "Name; DROP"})
    broken = Salesforce(ORG, "sf-test", transport=httpx.MockTransport(
        lambda r: httpx.Response(401, text="INVALID_SESSION_ID " * 50)))
    with pytest.raises(SalesforceError) as error:
        push(broken, GRID, {"employees": "NumberOfEmployees"})
    assert str(error.value).startswith("Salesforce 401") and len(str(error.value)) < 330
