import csv

import pytest
from sqlalchemy import select
from test_reasoning import setup
from test_research import run

from shared.models import Row

# The app image leaves evals/ out. CI runs from the repository, where it exists.
grade = pytest.importorskip("evals.grade")


def fill(path, **answers):
    with open(path, newline="", encoding="utf-8-sig") as file:
        lines = list(csv.DictReader(file))
    for line in lines:
        line.update(answers.get(line["question"], {}))
    path.unlink()
    grade.write(path, grade.FIELDS, lines)


def test_sheet_to_score(client, db, tmp_path, monkeypatch, capsys):
    t, a, _, _ = setup(client)
    run(client, db, t)
    row = db.scalar(select(Row.id).filter_by(table_id=t))
    fix = f"/v1/tables/{t}/cells/{row}/{a['id']}/correction"
    assert client.put(fix, json={"value": 410}).is_success

    def get(path):
        response = client.get(path)
        assert response.is_success, response.text
        return response.json(), response.headers

    monkeypatch.setattr(grade, "http", lambda base, key: get)
    monkeypatch.chdir(tmp_path)
    grade.main(["sheet", str(t), "ann", "ben"])
    ann, ben = tmp_path / "grades/ann.csv", tmp_path / "grades/ben.csv"
    lines = list(grade.read(ann).values())
    assert [(x["question"], x["answer"]) for x in lines] == [
        ("employees", "410"),
        ("fit", "true"),
    ]
    assert lines[0]["company"] == "example.org" and lines[1]["quote"] == "430"
    with pytest.raises(SystemExit, match="Already there"):
        grade.main(["sheet", str(t), "ann"])

    good = {"verdict": "Right ", "source_supports": "yes"}
    fill(ann, employees=good, fit=good)
    fill(ben, employees=good, fit={"verdict": "wrong", "source_supports": "yes"})
    capsys.readouterr()
    grade.main(["score", str(ann), str(ben)])
    out = capsys.readouterr().out
    assert "right             100% (1 of 1" in out
    assert "right             0% to 100%, until 1 disputed" in out

    settle = tmp_path / "grades/to-settle.csv"
    with open(settle, newline="", encoding="utf-8-sig") as file:
        dispute = next(csv.DictReader(file))
    assert dispute["graders_said"] == "right / wrong" and dispute["verdict"] == ""
    settle.unlink()
    grade.write(settle, list(dispute), [{**dispute, "verdict": "wrong"}])
    grade.main(["score", str(ann), str(ben), "--settled", str(settle)])
    out = capsys.readouterr().out
    assert "0% (0 of 1" in out and "disputed" not in out


def line(answer, verdict, support="", result=1):
    return {
        "result_id": result,
        "question": "q",
        "answer": answer,
        "verdict": verdict,
        "source_supports": support,
        "notes": "",
    }


def test_blanks_and_unsure_never_count_as_right():
    sheet = {
        1: line("5", "right", "no"),
        2: line("6", "wrong", "yes"),
        3: line("", "right"),
        4: line("", "wrong"),
        5: line("7", "unsure"),
        6: line("8", ""),
    }
    q = grade.score([sheet])[0]["q"]
    assert (q["asked"], q["answered"], q["right"], q["wrong"]) == (6, 4, 1, 1)
    assert (q["blank_right"], q["blank_wrong"]) == (1, 1)
    assert (q["unsure"], q["ungraded"], q["disputed"]) == (1, 1, 0)
    assert (q["supported"], q["unsupported"]) == (1, 1)


def test_bad_input_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="different answers"):
        grade.score([{1: line("5", "right")}, {1: line("5", "right", result=2)}])
    reformatted = [{1: line("2026-01-02", "right")}, {1: line("02/01/2026", "right")}]
    assert grade.score(reformatted)[0]["q"]["right"] == 1
    path = tmp_path / "a.csv"
    path.write_text("row_id,column_id,verdict\n1,2,mostly\n")
    with pytest.raises(SystemExit, match="row 2: verdict is 'mostly'"):
        grade.read(path)


def test_range_and_formula_safety():
    low, high = grade.interval(45, 50)
    assert round(low, 2) == 0.79 and round(high, 2) == 0.96
    assert grade.safe("=HYPERLINK(1)").startswith("'")
    assert grade.is_people([{"name": "A"}]) and not grade.is_people(["SOC 2"])
