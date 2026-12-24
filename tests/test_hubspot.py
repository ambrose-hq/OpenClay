import json

import httpx
import pytest

from integrations.hubspot import HubSpot, HubSpotError, push

GRID = {
    "columns": [
        {"id": 1, "name": "employees", "kind": "research"},
        {"id": 2, "name": "fit", "kind": "reasoning"},
    ],
    "rows": [
        {"inputs": {"domain": "acme.com"}, "values": {"1": 450, "2": True}},
        {"inputs": {"domain": "WWW.Beta.io"}, "values": {"1": 12, "2": False}},
        {"inputs": {"domain": "gamma.org"}, "values": {"1": 900, "2": True}},
        {"inputs": {"domain": ""}, "values": {"1": 5, "2": True}},
    ],
}


class FakeHubSpot:
    """Companies in memory, with HubSpot's request shapes."""

    def __init__(self, companies=None, throttle=0):
        self.companies = dict(companies or {})
        self.properties = {"domain", "numberofemployees"}
        self.throttle = throttle
        self.calls = []

    def __call__(self, request):
        self.calls.append((request.method, request.url.path))
        assert request.headers["authorization"] == "Bearer pat-test"
        if self.throttle:
            self.throttle -= 1
            return httpx.Response(429, headers={"Retry-After": "1"})
        body = json.loads(request.content) if request.content else {}
        path = request.url.path
        if path.startswith("/crm/v3/properties/companies/"):
            name = path.rsplit("/", 1)[1]
            return httpx.Response(200 if name in self.properties else 404, json={})
        if path == "/crm/v3/properties/companies":
            self.properties.add(body["name"])
            return httpx.Response(201, json={})
        if path.endswith("/search"):
            wanted = set(body["filterGroups"][0]["filters"][0]["values"])
            assert len(wanted) <= 100
            hits = [
                {"id": i, "properties": {"domain": c["domain"]}}
                for i, c in self.companies.items()
                if c["domain"] in wanted
            ]
            return httpx.Response(200, json={"results": hits})
        if path.endswith("/batch/update"):
            for item in body["inputs"]:
                self.companies[item["id"]].update(item["properties"])
            return httpx.Response(200, json={})
        if path.endswith("/batch/create"):
            assert len(body["inputs"]) <= 100
            for item in body["inputs"]:
                self.companies[str(len(self.companies) + 100)] = dict(item["properties"])
            return httpx.Response(201, json={})
        return httpx.Response(404, json={})


def client(fake):
    return HubSpot("pat-test", transport=httpx.MockTransport(fake), sleep=lambda s: None)


def test_updates_existing_and_creates_the_rest_without_duplicates():
    fake = FakeHubSpot({"7": {"domain": "acme.com", "name": "Acme"}})
    mapping = {"employees": "numberofemployees"}
    assert push(client(fake), GRID, mapping) == {
        "updated": 1, "created": 2, "created_properties": [], "left_out": 0
    }
    assert fake.companies["7"] == {
        "domain": "acme.com", "name": "Acme", "numberofemployees": 450
    }
    domains = sorted(c["domain"] for c in fake.companies.values())
    assert domains == ["acme.com", "beta.io", "gamma.org"]
    # A second push changes nothing and creates nothing.
    assert push(client(fake), GRID, mapping)["created"] == 0
    assert len(fake.companies) == 3


def test_only_pushes_rows_that_pass_and_creates_missing_properties():
    fake = FakeHubSpot()
    result = push(
        client(fake), GRID, {"employees": "numberofemployees", "fit": "openclay_fit"},
        only="fit", create_properties=True,
    )
    assert result == {
        "updated": 0, "created": 2, "created_properties": ["openclay_fit"], "left_out": 0
    }
    assert {c["domain"] for c in fake.companies.values()} == {"acme.com", "gamma.org"}
    assert all(c["openclay_fit"] == "true" for c in fake.companies.values())


@pytest.mark.parametrize("blank", [{}, {"1": None}, {"1": ""}, {"1": []}])
def test_a_missing_answer_never_clears_the_customers_value(blank):
    fake = FakeHubSpot({"7": {"domain": "acme.com", "numberofemployees": 300}})
    grid = {**GRID, "rows": [
        {"inputs": {"domain": "acme.com"}, "values": {**blank, "2": False}},
        {"inputs": {"domain": "new.com"}, "values": blank},
    ]}
    mapping = {"employees": "numberofemployees"}
    result = push(client(fake), grid, {**mapping, "fit": "openclay_fit"})
    assert (result["updated"], result["created"]) == (1, 1)
    # A real "no" is still sent.
    assert fake.companies["7"] == {
        "domain": "acme.com", "numberofemployees": 300, "openclay_fit": "false"
    }
    # A company with nothing new to say is left alone.
    assert push(client(fake), grid, mapping)["updated"] == 0


def test_answers_with_rejected_proof_are_never_sent():
    fake = FakeHubSpot({"7": {"domain": "acme.com", "numberofemployees": 300}})
    grid = {**GRID, "rows": [
        {"inputs": {"domain": "acme.com"}, "values": {"1": 450, "2": True}, "weak": [1]},
        {"inputs": {"domain": "beta.io"}, "values": {"1": 12, "2": True}, "weak": [1, 2]},
    ]}
    mapping = {"employees": "numberofemployees", "fit": "openclay_fit"}
    result = push(client(fake), grid, mapping, only="fit")
    assert (result["updated"], result["created"], result["left_out"]) == (1, 0, 1)
    # The proven answer goes, and the customer's own number stays.
    assert fake.companies == {
        "7": {"domain": "acme.com", "numberofemployees": 300, "openclay_fit": "true"}
    }


def test_a_missing_answer_does_not_turn_a_number_property_into_text():
    sent = []

    def record(request):
        if request.url.path == "/crm/v3/properties/companies":
            sent.append(json.loads(request.content)["type"])
        return fake(request)

    fake = FakeHubSpot()
    rows = [{"inputs": {"domain": "a.com"}, "values": {"1": 5}}, {"inputs": {"domain": "b.com"}, "values": {}}]
    push(client(record), {**GRID, "rows": rows}, {"employees": "headcount"}, create_properties=True)
    assert sent == ["number"]


def test_large_tables_are_sent_in_batches_of_100():
    grid = {
        "columns": GRID["columns"],
        "rows": [{"inputs": {"domain": f"c{i}.com"}, "values": {"1": i}} for i in range(250)],
    }
    fake = FakeHubSpot()
    assert push(client(fake), grid, {"employees": "numberofemployees"})["created"] == 250
    assert fake.calls.count(("POST", "/crm/v3/objects/companies/batch/create")) == 3


def test_retries_after_rate_limit():
    fake = FakeHubSpot(throttle=2)
    assert push(client(fake), GRID, {"employees": "numberofemployees"})["created"] == 3


def test_unknown_columns_and_errors_are_reported():
    with pytest.raises(HubSpotError, match="Unknown columns: nope"):
        push(client(FakeHubSpot()), GRID, {"nope": "x"})
    broken = HubSpot(
        "pat-test",
        transport=httpx.MockTransport(lambda r: httpx.Response(401, text="x" * 1000)),
    )
    with pytest.raises(HubSpotError) as error:
        push(broken, GRID, {"employees": "numberofemployees"})
    assert str(error.value).startswith("HubSpot 401") and len(str(error.value)) < 330
