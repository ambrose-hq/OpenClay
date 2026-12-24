from decimal import Decimal

import pytest
from sqlalchemy import select
from test_workspaces import account

from shared.models import Run, Table, Workspace
from shared.provider_runtime import Result
from shared.providers import Providers

GOAL = "Who sells automated equipment for assembling printed circuits?"
PATH = "/v1/builder"
BODY = {
    "goal": GOAL,
    "use_model": True,
    "provider": "openai",
    "model": "demo",
    "budget": "1",
}


@pytest.fixture(autouse=True)
def prices(monkeypatch):
    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"openai/demo/input":1,"openai/demo/output":1}'
    )


def test_proposal_charged_once_and_bound_to_workspace(client, db, monkeypatch):
    from shared.models import ProposalReceipt

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, alice = account(db, "alice")
    _, bob = account(db, "bob")
    client.headers.update(alice)
    calls = []

    def model(self, provider, model, prompt):
        calls.append(prompt)
        return Result(
            {
                "json": {
                    "version": 1,
                    "columns": [
                        {
                            "definition": {
                                "name": "automation",
                                "input_field": "domain",
                                "prompt": "Is the company an equipment vendor?",
                            }
                        }
                    ],
                }
            },
            Decimal("0.0005"),
        )

    monkeypatch.setattr(Providers, "chat", model)
    assert client.post(PATH + "/preview", json={**BODY, "budget": 0}).status_code == 409
    assert not calls
    result = client.post(PATH + "/preview", json=BODY)
    assert result.is_success, result.text
    p = result.json()
    assert p["source"] == "model" and p["columns"][0]["name"] == "automation"
    receipt = db.scalar(select(ProposalReceipt))
    assert receipt.cost == Decimal(p["cost"]) == Decimal("0.0005")
    assert receipt.status == "model" and receipt.id == p["receipt_id"]
    assert not db.scalar(select(Table.id))
    creation = {"goal": GOAL, "preview_id": p["preview_id"]}
    assert client.post(PATH, json=creation, headers=bob).status_code == 409
    assert client.post(PATH, json={**creation, "goal": "different"}).status_code == 409
    saved = client.post(PATH, json=creation)
    assert (
        saved.status_code == 201 and saved.json()["columns"][0]["name"] == "automation"
    )
    assert len(calls) == 1 and not db.scalar(select(Run.id))


@pytest.mark.parametrize(
    "column",
    [
        {"name": "x", "formula": "x == 1"},
        {"name": "y", "input_field": "missing", "prompt": "Question"},
        {"key": "not a recipe"},
        {"name": "z", "instruction": "Greet {{domain}}"},
        {"name": "z", "formula": "LEN({{domain}})", "value_type": "number"},
    ],
)
def test_invalid_model_recipe_falls_back(client, db, monkeypatch, column):
    monkeypatch.setattr(
        Providers,
        "chat",
        lambda *_: Result(
            {"json": {"version": 1, "columns": [{"definition": column}]}},
            Decimal("0.0002"),
        ),
    )
    p = client.post(PATH + "/preview", json=BODY).json()
    assert p["source"] == "fallback" and p["columns"][0]["name"] == "answer"
    assert Decimal(p["cost"]) == Decimal("0.0002")


def test_synthetic_model_does_not_leak_to_paid_mode(client, db, monkeypatch):
    db.get(Workspace, 1).test_mode = True
    db.commit()
    monkeypatch.delenv("OPENCLAY_PRICES")
    monkeypatch.setattr(Providers, "chat", lambda *_: pytest.fail("paid call"))
    p = client.post(PATH + "/preview", json={**BODY, "budget": 0}).json()
    assert p["source"] == "synthetic" and Decimal(p["cost"]) == 0
    db.get(Workspace, 1).test_mode = False
    db.commit()
    assert (
        client.post(
            PATH, json={"goal": GOAL, "preview_id": p["preview_id"]}
        ).status_code
        == 409
    )


def test_monthly_cap_blocks_proposal_and_ambiguous_call_is_recorded(
    client, db, monkeypatch
):
    from test_partners import auth, create

    from shared.models import ProposalReceipt
    from shared.provider_runtime import LostResponse

    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    _, owner = account(db, "agency")
    client.headers.update(owner)
    customer = create(client, cap=0)
    key = auth(customer["token"])
    called = []

    def lost(*args):
        called.append(True)
        raise LostResponse("No response")

    monkeypatch.setattr(Providers, "chat", lost)
    assert client.post(PATH + "/preview", json=BODY, headers=key).status_code == 409
    assert not called and not db.scalar(select(ProposalReceipt.id))
    path = f"/v1/clients/{customer['id']}"
    assert client.patch(path, json={"monthly_cap": 1}).is_success
    assert client.post(PATH + "/preview", json=BODY, headers=key).status_code == 422
    receipt = db.scalar(select(ProposalReceipt))
    assert receipt.status == "unknown" and receipt.cost > 0
    assert Decimal(client.get(path + "/usage").json()["spent"]) == receipt.cost


def test_invalid_json_preserves_billed_cost(client, db, monkeypatch):
    from shared.provider_runtime import InvalidModelContent

    def malformed(*args):
        raise InvalidModelContent("Invalid model content", Decimal("0.0004"))

    monkeypatch.setattr(Providers, "chat", malformed)
    response = client.post(PATH + "/preview", json=BODY)
    assert response.is_success
    p = response.json()
    assert p["source"] == "fallback" and Decimal(p["cost"]) == Decimal("0.0004")
    assert client.post(
        PATH, json={"goal": GOAL, "preview_id": p["preview_id"]}
    ).is_success
