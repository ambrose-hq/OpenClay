from test_reasoning import setup
from test_research import run


def test_grid(client, db):
    t, *_ = setup(client)
    assert client.post("/csv/headers", json={"csv_text": 'Site,"A,B"\na,b'}).json() == [
        "Site",
        "A,B",
    ]
    run(client, db, t)
    assert client.get("/tables").json()[0]["id"] == t
    table = client.get(f"/tables/{t}").json()
    row = table["rows"][0]
    col = table["columns"][1]["id"]
    assert row["values"][str(col)] is True
    history = client.get(f"/tables/{t}/cells/{row['id']}/{col}").json()
    assert history[0]["current"] and history[0]["evidence"][0]["quote"] == "430"
