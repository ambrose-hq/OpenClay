"""Compare current answers using stored industry and employee count only."""

from sqlalchemy import Numeric, case, func, literal_column, select

from shared.models import Cell, CellRun, Column, Row
from shared.workspaces import workspace_id

BANDS = (0, 11, 51, 201, 501, 1001, 5001)


def live(db, name, kind="research"):
    return (
        select(
            CellRun.row_id,
            CellRun.value,
            CellRun.id,
            CellRun.change,
            CellRun.recipe_version_hash,
        )
        .join(Cell, Cell.latest_run_id == CellRun.id)
        .join(Column, Column.id == Cell.column_id)
        .where(
            Column.kind == kind,
            Column.name == name,
            CellRun.workspace_id == workspace_id(db),
        )
    )


def cohort(db, row, name, facts, version=None):
    industry = facts.get("industry")
    count = facts.get("employees")
    if (
        not isinstance(industry, str)
        or not industry.strip()
        or type(count) not in (int, float)
        or count < 0
    ):
        return
    low = max(i for i in BANDS if i <= count)
    high = next((i for i in BANDS if i > count), None)
    sector = live(db, "industry").subquery()
    size = live(db, "employees").subquery()
    judgment = live(db, name, "reasoning").subquery()
    employees = case(
        (func.jsonb_typeof(size.c.value) == "number", size.c.value.cast(Numeric))
    )
    query = (
        select(Row, judgment.c.value, judgment.c.change, employees)
        .join(sector, sector.c.row_id == Row.id)
        .join(size, size.c.row_id == Row.id)
        .join(judgment, judgment.c.row_id == Row.id)
        .where(
            Row.id != row.id,
            Row.row_key != row.row_key,
            func.lower(func.btrim(sector.c.value.op("#>>")(literal_column("'{}'"))))
            == industry.strip().lower(),
            employees >= low,
            func.jsonb_typeof(judgment.c.value) == "boolean",
        )
        .order_by(judgment.c.id.desc())
    )
    if high is not None:
        query = query.where(employees < high)
    if version:
        query = query.where(
            judgment.c.change["kind"].astext == "user_correction",
            judgment.c.recipe_version_hash == version,
        )
    for peer, value, change, n in db.execute(query.limit(3 if version else 20)):
        info = {"industry": industry[:120], "employees": int(n), "judgment": value}
        if not version:
            info.update(
                table_id=peer.table_id,
                row_id=peer.id,
                key=peer.row_key,
                corrected=(change or {}).get("kind") == "user_correction",
            )
        yield info


def examples(db, row, name, values, spec, version):
    if not spec.get("use_examples"):
        return []
    return list(cohort(db, row, name, values, version))
