from sqlalchemy import select
from test_reasoning import setup
from test_research import run

from api.csv_io import csv_value
from shared.init_key import initialize
from shared.models import CellRun, Table


def test_key_file(tmp_path, monkeypatch):
    path = tmp_path / "key"
    monkeypatch.delenv("OPENCLAY_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("OPENCLAY_KEY_FILE", str(path))
    initialize()
    key = path.read_bytes()
    initialize()
    assert path.read_bytes() == key


def test_safe_numbers():
    for n in ("-0.75", "+12", "-3e-4"):
        assert csv_value(n) == n
    for expr in ("-1+2", "+2-3", "@x", "=2", "\t-1"):
        assert csv_value(expr).startswith("'")


def test_delete_table(client, db):
    t, *_ = setup(client)
    other, *_ = setup(client)
    run(client, db, t)
    run(client, db, other)
    assert client.post(
        f"/tables/{t}/simulate",
        json={
            "name": "test",
            "criterion": {"name": "fit", "formula": "employees >= 500"},
        },
    ).is_success
    path = f"/tables/{t}"
    assert client.delete(path, params={"confirm": "wrong"}).status_code == 409
    assert (
        client.delete(path, params={"confirm": db.get(Table, t).name}).status_code
        == 204
    )
    assert not db.scalar(select(CellRun.id).filter_by(table_id=t))
    assert db.scalar(select(CellRun.id).filter_by(table_id=other))
