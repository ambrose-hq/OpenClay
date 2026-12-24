import pytest
from test_blame import compare
from test_research import add, run

from shared.formulas import formula_value


@pytest.mark.parametrize(
    ("expression", "answer"),
    [
        ("no and absent", False),
        ("absent and no", False),
        ("yes or absent", True),
        ("absent or yes", True),
        ("yes and absent", None),
        ("no or absent", None),
        ("not absent", None),
        ("not (yes and absent)", None),
        ("not (no and absent)", True),
        ("not (absent or yes)", False),
        ("absent == False", None),
        ("absent != True", None),
        ("absent < 1", None),
        ("not (absent >= 5)", None),
        ("not (absent in [1,2])", None),
        ("absent not in [1,2]", None),
        ("absent < 1 < 0", False),
        ("0 < absent < 10", None),
        ("yes or absent == 7", True),
        ("(absent and yes) or (yes and not no)", True),
    ],
)
def test_partial_logic(expression, answer):
    for facts in (
        {"yes": True, "no": False},
        {"yes": True, "no": False, "absent": None},
    ):
        assert formula_value(expression, facts) is answer


def create(client, expression="recent and local", local=""):
    table = client.post(
        "/v1/tables/import",
        json={
            "csv_text": f"Domain,Recent,Local\nexample.org,false,{local}\n",
            "mapping": {"Domain": "domain", "Recent": "r", "Local": "l"},
            "row_key_field": "domain",
        },
    ).json()["table_id"]
    root = f"/v1/tables/{table}"
    recent, city = [
        add(
            client,
            table,
            name=name,
            source="input",
            input_field=field,
            value_type="bool",
        ).json()["id"]
        for name, field in (("recent", "r"), ("local", "l"))
    ]
    fit = client.post(
        root + "/reasoning", json={"name": "fit", "formula": expression}
    ).json()["id"]
    row = client.get(root).json()["rows"][0]["id"]
    return table, root, row, recent, city, fit


def result(client, root, col):
    return client.get(root).json()["rows"][0]["values"].get(str(col))


def preview(client, root, expression):
    response = client.post(
        root + "/simulate",
        json={"name": "trial", "criterion": {"name": "fit", "formula": expression}},
    )
    assert response.is_success, response.text
    return response.json()


def test_live_simulate_apply_undo_and_history(client, db):
    t, root, row, _, _city, fit = create(client)
    first = run(client, db, t)
    assert first["done"] == 2 and first["unsupported"] == 1
    assert result(client, root, fit) is False
    assert client.get(root).json()["rows"][0]["outdated"] == []
    history = client.get(root + f"/cells/{row}/{fit}").json()
    assert len(history[0]["evidence"]) == 1
    unknown = preview(client, root, "recent or not local")
    assert unknown["rows"][0]["after"] is None and unknown["rows"][0]["missing"] == [
        "local"
    ]
    assert client.post(f"/scenarios/{unknown['id']}/apply", json={}).status_code == 409
    draft = preview(client, root, "local or not recent")
    detail = draft["rows"][0]
    assert detail["before"] is False and detail["after"] is True
    assert detail["missing"] == [] and "local" not in detail["facts"]
    assert (
        draft["summary"]["refresh"] == 0
        and float(draft["summary"]["refresh_estimate"]) == 0
    )
    assert client.post(f"/scenarios/{draft['id']}/apply", json={}).is_success
    assert result(client, root, fit) is True
    after = run(client, db, t)
    report = compare(client, t, fit, first["id"], after["id"])
    assert report.is_success, report.text
    assert report.json()["delta"] == 1 and report.json()["confirmed"]
    assert report.json()["changes"][0]["kind"] == "formula"
    assert client.post(f"/scenarios/{draft['id']}/undo").is_success
    assert result(client, root, fit) is False


def test_corrections_and_withdrawal_do_not_turn_unknown_into_false(client, db):
    t, root, row, recent, city, fit = create(client)
    run(client, db, t)
    path = root + f"/cells/{row}"
    assert client.put(path + f"/{recent}/correction", json={"value": True}).is_success
    run(client, db, t)
    assert result(client, root, fit) is None
    assert preview(client, root, "recent and local")["rows"][0]["after"] is None
    assert client.put(path + f"/{city}/correction", json={"value": True}).is_success
    filled = run(client, db, t)
    assert result(client, root, fit) is True
    assert client.delete(path + f"/{city}/correction").is_success
    blank = run(client, db, t)
    assert result(client, root, fit) is None
    assert (
        compare(client, t, fit, filled["id"], blank["id"], metric="filled").json()[
            "delta"
        ]
        == -1
    )
    assert client.put(path + f"/{fit}/correction", json={"value": False}).is_success
    run(client, db, t)
    assert result(client, root, fit) is False
    assert preview(client, root, "recent and local")["rows"][0]["mode"] == "correction"
    assert client.delete(path + f"/{fit}/correction").is_success
    run(client, db, t)
    assert result(client, root, fit) is None


def test_stale_parent_is_excluded_from_decision_and_proof(client, db):
    t, root, row, _recent, _city, fit = create(client, local="true")
    run(client, db, t)
    assert client.patch(root + f"/rows/{row}", json={"inputs": {"l": ""}}).is_success
    refreshed = run(client, db, t)
    assert refreshed["status"] == "completed" and result(client, root, fit) is False
    history = client.get(root + f"/cells/{row}/{fit}").json()
    live = next(h for h in history if h["current"])
    assert len(live["evidence"]) == 1
    assert client.patch(
        root + f"/rows/{row}", json={"inputs": {"r": "true"}}
    ).is_success
    run(client, db, t)
    assert result(client, root, fit) is None
    detail = preview(client, root, "recent and local")["rows"][0]
    assert detail["before"] is None and detail["after"] is None
    assert not any(
        h["current"] for h in client.get(root + f"/cells/{row}/{fit}").json()
    )
