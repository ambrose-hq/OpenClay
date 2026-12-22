"""Have people check a table's answers by hand, then measure how often it is right.

Needs only Python. Sheets hold company data, so they go in grades/, which git ignores.

1. Make one sheet per grader. They fill it in without comparing notes.
       OPENCLAY_KEY=<workspace key> python3 -m evals.grade sheet TABLE_ID arnab naman
2. Score them. Answers they disagree on go to grades/to-settle.csv.
       python3 -m evals.grade score grades/arnab.csv grades/naman.csv
3. Settle those together, fill in the verdicts, and score again.
       python3 -m evals.grade score grades/arnab.csv grades/naman.csv --settled grades/to-settle.csv

Filling in a sheet:
  verdict          right, wrong or unsure. For an empty answer, "right" means the
                   information really isn't public, and "wrong" means you found it.
  source_supports  yes or no: does the quoted source back up the answer?
  right_answer     what it should have been, when the verdict is wrong.
"""

import argparse
import csv
import json
import math
import os
import random
import sys
import urllib.request
from pathlib import Path

FIELDS = [
    "row_id",
    "column_id",
    "result_id",
    "company",
    "question",
    "answer",
    "source",
    "quote",
    "verdict",
    "source_supports",
    "right_answer",
    "notes",
]
VERDICTS = {"right", "wrong", "unsure"}
SUPPORT = {"yes", "no"}


def http(base, key):
    def get(path):
        request = urllib.request.Request(base.rstrip("/") + path)
        if key:
            request.add_header("Authorization", "Bearer " + key)
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response), response.headers

    return get


def safe(text):
    """Stop a spreadsheet from running text taken from a web page as a formula."""
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def shown(value):
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def is_people(value):
    return isinstance(value, list) and any(isinstance(v, dict) for v in value)


def collect(get, table_id, companies, seed=0):
    """A random sample of companies, with every answer and its sources."""
    rows, offset = [], 0
    while offset is not None:
        path = f"/v1/tables/{table_id}?limit=500&offset={offset}"
        grid, headers = get(path)
        rows += grid["rows"]
        following = headers.get("X-Next-Offset")
        offset = int(following) if following else None
    rows = sorted(
        random.Random(seed).sample(rows, min(companies, len(rows))),
        key=lambda r: r["id"],
    )
    lines = []
    for column in grid["columns"]:
        cid = str(column["id"])
        # People's names and emails stay out of files that get passed around.
        if any(is_people(r["values"].get(cid)) for r in rows):
            continue
        for row in rows:
            history, _ = get(f"/v1/tables/{table_id}/cells/{row['id']}/{cid}")
            current = next((h for h in history if h["current"]), None)
            evidence = current["evidence"] if current else []
            lines.append(
                {
                    "row_id": row["id"],
                    "column_id": cid,
                    "result_id": current["id"] if current else "",
                    "company": safe(
                        row["domain"] or next(iter(row["inputs"].values()), "") or ""
                    ),
                    "question": safe(column["name"]),
                    "answer": safe(shown(current["value"] if current else None)),
                    "source": safe("\n".join(e["url"] for e in evidence)),
                    "quote": safe("\n".join(e["quote"] for e in evidence)),
                }
            )
    return lines


def write(path, fields, lines):
    # "x" refuses to replace a file, which may hold someone's finished grading.
    with open(path, "x", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fields, restval="")
        writer.writeheader()
        writer.writerows(lines)


def read(path):
    """Grades by cell. Rejects anything but the expected words."""
    graded = {}
    with open(path, newline="", encoding="utf-8-sig") as file:
        for number, line in enumerate(csv.DictReader(file), 2):
            for field, allowed in (("verdict", VERDICTS), ("source_supports", SUPPORT)):
                line[field] = (line.get(field) or "").strip().lower()
                if line[field] and line[field] not in allowed:
                    raise SystemExit(
                        f"{path}, row {number}: {field} is '{line[field]}'. "
                        f"Use {', '.join(sorted(allowed))}."
                    )
            graded[line["row_id"], line["column_id"]] = line
    return graded


def interval(hits, n):
    """95% Wilson range: how far the true rate could be from this sample's."""
    if not n:
        return None
    z = 1.96
    p = hits / n
    middle = (p + z * z / (2 * n)) / (1 + z * z / n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0, middle - spread), min(1, middle + spread)


def agreed(sheets, key, field):
    """The graders' shared answer, or None if anyone skipped it or they differ."""
    said = {sheet[key][field] for sheet in sheets}
    return said.pop() if len(said) == 1 else None


def score(sheets, settled=None):
    first = sheets[0]
    for sheet in sheets[1:]:
        # Compare ids, because Excel can rewrite dates and numbers when it saves.
        if sheet.keys() != first.keys() or any(
            sheet[k]["result_id"] != first[k]["result_id"] for k in first
        ):
            raise SystemExit("The sheets hold different answers. Grade the same export.")
    settled = settled or {}
    questions = {}
    disputes = []
    for key, line in first.items():
        q = questions.setdefault(
            line["question"],
            dict.fromkeys(
                (
                    *("asked", "answered", "right", "wrong", "blank_right"),
                    *("blank_wrong", "unsure", "ungraded", "disputed", "blank_disputed"),
                    *("supported", "unsupported"),
                ),
                0,
            ),
        )
        answered = line["answer"] != ""
        q["asked"] += 1
        q["answered"] += answered
        verdict = agreed(sheets, key, "verdict")
        if verdict is None:
            verdict = settled.get(key, {}).get("verdict")
        if verdict in ("right", "wrong"):
            q[verdict if answered else "blank_" + verdict] += 1
        elif verdict == "unsure":
            q["unsure"] += 1
        elif any(not sheet[key]["verdict"] for sheet in sheets):
            q["ungraded"] += 1
        else:
            q["disputed" if answered else "blank_disputed"] += 1
            said = " / ".join(s[key]["verdict"] for s in sheets)
            notes = " / ".join(filter(None, (s[key]["notes"] for s in sheets)))
            disputes.append(
                {**line, "verdict": "", "graders_said": said, "notes": notes}
            )
        support = agreed(sheets, key, "source_supports")
        if answered and support:
            q["supported" if support == "yes" else "unsupported"] += 1
    return questions, disputes


def rate(hits, misses):
    n = hits + misses
    if not n:
        return "not graded"
    low, high = interval(hits, n)
    return f"{hits / n:.0%} ({hits} of {n}, likely {low:.0%} to {high:.0%})"


def accuracy(q):
    """Leaving disputes out would flatter the score, so show what they could do."""
    if not q["disputed"]:
        return rate(q["right"], q["wrong"])
    n = q["right"] + q["wrong"] + q["disputed"]
    worst, best = q["right"] / n, (q["right"] + q["disputed"]) / n
    return f"{worst:.0%} to {best:.0%}, until {q['disputed']} disputed are settled"


def report(questions):
    lines = []
    for name, q in questions.items():
        lines += [
            name,
            f"  answered          {q['answered']} of {q['asked']}",
            f"  right             {accuracy(q)}",
            f"  source backs it   {rate(q['supported'], q['unsupported'])}",
        ]
        if q["asked"] > q["answered"]:
            lines.append(
                f"  blanks            {q['blank_wrong']} could have been found, "
                f"{q['blank_right']} could not, {q['blank_disputed']} disputed"
            )
        left = {k: q[k] for k in ("unsure", "ungraded") if q[k]}
        if left:
            counts = ", ".join(f"{n} {k}" for k, n in left.items())
            lines.append(f"  not counted       {counts}")
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.grade",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    sheet = commands.add_parser("sheet", help="make one sheet per grader")
    sheet.add_argument("table_id", type=int)
    sheet.add_argument("graders", nargs="+")
    sheet.add_argument("--companies", type=int, default=50)
    sheet.add_argument("--api", default="http://127.0.0.1:8000")
    scoring = commands.add_parser("score", help="score finished sheets")
    scoring.add_argument("sheets", nargs="+", type=Path)
    scoring.add_argument("--settled", type=Path)
    args = parser.parse_args(argv)

    if args.command == "sheet":
        folder = Path("grades")
        folder.mkdir(exist_ok=True)
        paths = [folder / f"{name}.csv" for name in args.graders]
        taken = [str(p) for p in paths if p.exists()]
        if taken:
            raise SystemExit(f"Already there, move it first: {', '.join(taken)}")
        get = http(args.api, os.getenv("OPENCLAY_KEY"))
        lines = collect(get, args.table_id, args.companies)
        for path in paths:
            write(path, FIELDS, lines)
            print(f"{path}: {len(lines)} answers to check")
        return
    sheets = [read(path) for path in args.sheets]
    questions, disputes = score(sheets, read(args.settled) if args.settled else None)
    print(report(questions))
    if disputes and not args.settled:
        path = args.sheets[0].parent / "to-settle.csv"
        write(path, [*FIELDS, "graders_said"], disputes)
        print(f"{path}: {len(disputes)} answers the graders disagree on")


if __name__ == "__main__":
    sys.exit(main())
