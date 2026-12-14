import json

from clients import actions
from clients.__main__ import main
from worker.engine import work_one


def test_cli_loop(client, db, tmp_path, capsys, monkeypatch):
    class Local:
        def __enter__(self):
            return client

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(actions.httpx, "Client", lambda **kw: Local())

    def tick(seconds):
        while work_one(db):
            pass

    monkeypatch.setattr("clients.__main__.time.sleep", tick)

    def cli(*argv):
        main(["--json", *argv])
        return json.loads(capsys.readouterr().out)

    file = tmp_path / "sample.csv"
    file.write_text("Site,Count\nexample.org,430\n", encoding="utf8")
    t = str(
        cli(
            "create-table",
            "--name",
            "demo",
            "--row-key-field",
            "domain",
            "--fields",
            '["domain","count"]',
        )["table_id"]
    )
    assert (
        cli(
            "import-csv",
            "--table-id",
            t,
            "--file",
            str(file),
            "--mapping",
            '{"Site":"domain","Count":"count"}',
            "--row-key-field",
            "domain",
        )["inserted"]
        == 1
    )
    for kind, data in [
        (
            "research",
            {
                "name": "employees",
                "input_field": "count",
                "source": "input",
                "prompt": "Employee count",
            },
        ),
        ("reasoning", {"name": "fit", "formula": "employees >= 200"}),
    ]:
        cli(
            "add-column",
            "--table-id",
            t,
            "--kind",
            kind,
            "--definition",
            json.dumps(data),
        )
    assert cli("run", "--table-id", t, "--wait")["done"] == 2
    scenario = cli(
        "simulate",
        "--table-id",
        t,
        "--name",
        "Large",
        "--criterion",
        '{"name":"fit","formula":"employees >= 500"}',
    )
    assert scenario["summary"]["dropped"] == 1
    cli("apply", "--scenario-id", str(scenario["id"]))
    assert cli("export", "--table-id", t).strip().endswith(",false")
