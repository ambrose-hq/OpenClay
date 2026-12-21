from sqlalchemy import select
from test_research import run
from test_workspaces import account

from shared.models import Row
from shared.provider_runtime import Result
from shared.providers import Providers


def test_similar_and_capped_examples(client, db, monkeypatch):
    monkeypatch.setenv("OPENCLAY_AUTH", "on")
    monkeypatch.setenv(
        "OPENCLAY_PRICES", '{"openai/demo/input":1,"openai/demo/output":1}'
    )
    _, owner = account(db, "main")
    _, other = account(db, "second")
    client.headers.update(owner)
    seen = []

    def reply(self, provider, model, prompt):
        seen.append(prompt)
        return Result({"json": {"value": False}})

    monkeypatch.setattr(Providers, "chat", reply)

    def make(lines):
        t = client.post(
            "/v1/import/clay",
            json={"csv_text": "Domain,Sector,Count\n" + lines, "key_field": "Domain"},
        ).json()["table_id"]
        path = f"/v1/tables/{t}"
        for key, name, prompt in [
            ("Sector", "industry", "Industry"),
            ("Count", "employees", "Employee count"),
        ]:
            assert client.post(
                path + "/research",
                json={
                    "input_field": key,
                    "name": name,
                    "source": "input",
                    "prompt": prompt,
                },
            ).is_success
        c = client.post(
            path + "/reasoning",
            json={
                "name": "fit",
                "depends_on": ["industry", "employees"],
                "prompt": "Target?",
                "model": "demo",
                "use_examples": True,
            },
        ).json()["id"]
        run(client, db, t)
        return [
            f"{path}/cells/{i}/{c}"
            for i in db.scalars(select(Row.id).filter_by(table_id=t).order_by(Row.id))
        ]

    rows = make(
        "".join(f"a{i}.org,Finance,150\n" for i in range(5))
        + "b.org,Finance,5000\nc.org,Software,150\n"
    )
    for cell in rows[:4]:
        assert client.put(
            cell + "/correction", json={"value": True, "reason": "private note"}
        ).is_success
    target = make("new.org,finance,100\n")[0] + "/similar"
    assert "untrusted" in seen[-1] and seen[-1].count('"judgment": true') == 3
    assert "private note" not in seen[-1] and "a1.org" not in seen[-1]
    result = client.get(target).json()
    assert len(result) == 5 and sum(r["corrected"] for r in result) == 4
    assert client.get(target, headers=other).status_code == 404
    client.headers.update(other)
    other_cell = make("z.org,Finance,150\n")[0]
    assert client.get(other_cell + "/similar").json() == []
    assert '"judgment"' not in seen[-1]


def test_synthetic_judgment_with_examples():
    from shared.sandbox import Synthetic
    from worker.reasoning import judge

    class Meter:
        def price(self, key):
            return 0

        def providers(self, session):
            return Synthetic()

        def call(self, step, cost, action):
            return action(None)

    answer, mode = judge(
        {"provider": "openai", "model": "demo", "prompt": "Fit?"},
        {},
        {"employees": 5},
        Meter(),
        [{"judgment": True}],
    )
    assert isinstance(answer, bool) and mode == "replay"
