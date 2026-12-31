from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from test_research import add, imported, run

from shared.models import Evidence, Receipt, Workspace
from shared.provider_runtime import Result
from shared.providers import Providers


@pytest.mark.parametrize(
    "verdict,flagged", [(True, False), (False, True), ("true", True)]
)
def test_checker_verifies_the_quote_separately(
    client, db, monkeypatch, verdict, flagged
):
    monkeypatch.setenv(
        "OPENCLAY_PRICES",
        '{"serper":0.01,"openai/demo/input":1,"openai/demo/output":1}',
    )
    url = "https://example.org/facts"
    monkeypatch.setattr(
        Providers, "search", lambda *_: Result({"results": [{"url": url}]})
    )
    monkeypatch.setattr(
        Providers,
        "fetch",
        lambda _, link: Result(
            {
                "text": "430 employees. Unrelated details."
                if link == url
                else "Example makes maps."
            }
        ),
    )
    prompts = []

    def chat(self, provider, model, prompt):
        prompts.append(prompt)
        if len(prompts) == 1:
            return Result(
                {"json": {"value": 430, "source_url": url, "quote": "430 employees."}}
            )
        assert "430 employees." in prompt and "Unrelated details" not in prompt
        assert "Example makes maps." in prompt
        assert datetime.now(UTC).date().isoformat() in prompt
        return Result(
            {"json": {"supported": verdict, "reason": "Checked quote."}},
            Decimal("0.0001"),
        )

    monkeypatch.setattr(Providers, "chat", chat)
    t = imported(client)
    col = add(client, t, model="demo", checker=True)
    assert col.is_success, col.text
    report = run(client, db, t)
    assert len(prompts) == 2 and Decimal(report["spent"]) == Decimal("0.0001")
    assert {"checker", "chat"} <= set(db.scalars(select(Receipt.step)))
    fact = db.scalar(select(Evidence))
    entry = client.get(f"/v1/tables/{t}/cells/{fact.row_id}/{col.json()['id']}").json()[
        0
    ]
    assert entry["value"] == 430
    check = entry["evidence"][0]["check"]
    assert check["flagged"] == flagged and Decimal(check["cost"]) == Decimal("0.0001")
    assert run(client, db, t)["skipped"] == 1 and len(prompts) == 2


def test_checker_test_mode(client, db, monkeypatch):
    db.get(Workspace, 1).test_mode = True
    db.commit()
    monkeypatch.delenv("OPENCLAY_PRICES", raising=False)
    t = imported(client)
    assert add(client, t, checker=True).is_success
    assert float(run(client, db, t)["spent"]) == 0
    assert db.scalar(select(Evidence)).verification["flagged"] is False


def test_contacts_estimate_before_refresh(client, db, monkeypatch):
    from test_contacts import add as contacts

    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"hunter.contacts":0.03,"apollo.contact":0.04}'
    )
    t = imported(client)
    assert contacts(client, t, limit=3, providers=["hunter", "apollo"]).is_success
    criterion = {"name": "fit", "formula": "sales != []"}
    assert client.post(f"/tables/{t}/reasoning", json=criterion).is_success
    result = client.post(
        f"/v1/tables/{t}/simulate", json={"name": "test", "criterion": criterion}
    )
    assert Decimal(result.json()["summary"]["refresh_estimate"]) == Decimal("0.09")
    assert db.scalar(select(Evidence)) is None
    from api.scenarios import PreviewMeter

    db.get(Workspace, 1).test_mode = True
    db.commit()
    monkeypatch.setattr(
        PreviewMeter, "price", lambda *_: pytest.fail("test preview requested a price")
    )
    sandbox = client.post(
        f"/v1/tables/{t}/simulate", json={"name": "sandbox", "criterion": criterion}
    )
    assert Decimal(sandbox.json()["summary"]["refresh_estimate"]) == 0


def test_a_second_model_checks_the_answer(client, db, monkeypatch):
    prices = '{"serper":0.01,"openai/writer/input":1,"openai/writer/output":1,"adaption/judge/input":1,"adaption/judge/output":1}'
    monkeypatch.setenv("OPENCLAY_PRICES", prices)
    monkeypatch.setenv("OPENCLAY_PROVIDER", "openai")
    monkeypatch.setenv("OPENCLAY_MODEL", "writer")
    monkeypatch.setenv("OPENCLAY_CHECKER_PROVIDER", "adaption")
    monkeypatch.setenv("OPENCLAY_CHECKER_MODEL", "judge")
    url = "https://example.org/facts"
    monkeypatch.setattr(
        Providers, "search", lambda *_: Result({"results": [{"url": url}]})
    )
    monkeypatch.setattr(Providers, "fetch", lambda *_: Result({"text": "430 staff."}))
    calls = []

    def chat(self, provider, model, prompt):
        calls.append((provider, model))
        answer = {"value": 430, "source_url": url, "quote": "430 staff."}
        verdict = {"supported": True, "reason": "Checked."}
        return Result({"json": verdict if model == "judge" else answer})

    monkeypatch.setattr(Providers, "chat", chat)
    charged = []
    monkeypatch.setattr(
        "worker.engine.reserve",
        lambda db, column, provider, *_: charged.append(provider),
    )
    t = imported(client)
    column = add(client, t, checker=True).json()
    assert column["spec"]["checker_model"] == "judge"
    assert run(client, db, t)["done"] == 1
    assert calls == [("openai", "writer"), ("adaption", "judge")]
    assert charged[-2:] == ["openai", "adaption"]
    check = db.scalar(select(Evidence)).verification
    assert (check["provider"], check["model"]) == ("adaption", "judge")
    recipe = client.get(f"/v1/tables/{t}/recipe").text
    assert "checker_model: judge" in recipe and "checker_provider: adaption" in recipe


def test_checker_model_choice(client, monkeypatch):
    monkeypatch.setenv("OPENCLAY_CHECKER_PROVIDER", "adaption")
    monkeypatch.setenv("OPENCLAY_CHECKER_MODEL", "judge")
    t = imported(client)
    # A customer who picks a model may have no key for our default checker.
    own = add(client, t, name="own", checker=True, provider="anthropic", model="x")
    assert "checker_model" not in own.json()["spec"]
    pair = {"checker_provider": "openai", "checker_model": "y"}
    both = add(client, t, name="both", checker=True, model="x", **pair).json()
    assert both["spec"].items() >= pair.items()
    same = {"provider": "openai", "model": "y", **pair}
    column = add(client, t, name="same", checker=True, **same)
    assert "checker_model" not in column.json()["spec"]
    half = add(client, t, name="half", checker=True, checker_model="y")
    assert half.status_code == 422
