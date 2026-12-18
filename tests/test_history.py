from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError

from shared.hashing import content_hash
from shared.models import (
    Cell,
    CellRun,
    Evidence,
    ReasoningColumn,
    RecipeVersion,
    ResearchColumn,
    Row,
    Run,
    Table,
)


@pytest.fixture
def sheet(db):
    table = Table(name="Companies", row_key_field="domain", key_type="domain")
    recipe = RecipeVersion(spec={"prompt": "Size?", "outputs": ["size"]})
    db.add_all([table, recipe])
    db.flush()
    row = Row(
        table_id=table.id, row_key="example.org", inputs={"domain": "example.org"}
    )
    column = ResearchColumn(
        table_id=table.id, name="Size", recipe_version_hash=recipe.content_hash
    )
    run = Run(table_id=table.id, scope={"all": True}, budget=5)
    db.add_all([row, column, run])
    db.flush()
    return row, column, run


def fact(row, run, kind, value):
    return Evidence(
        table_id=row.table_id,
        row_id=row.id,
        research_run_id=run.id,
        fact_key="size",
        value_type=kind,
        value=value,
        source_url="https://example.org",
        provider="fixture",
        quote="Source text",
        fetched_at=datetime.now(UTC),
        cost="0.001",
    )


@pytest.mark.parametrize(
    "kind,value",
    [
        ("number", 42),
        ("bool", False),
        ("string", "42"),
        ("date", "2024-02-29"),
        ("list", [1, 2]),
    ],
)
def test_fact_types(db, sheet, kind, value):
    row, _, run = sheet
    evidence = fact(row, run, kind, value)
    db.add(evidence)
    db.flush()
    db.refresh(evidence)
    assert evidence.value == value and evidence.value_type == kind
    assert evidence.research_run_id == run.id and evidence.fetched_at.tzinfo


@pytest.mark.parametrize(
    "kind,value",
    [
        ("number", True),
        ("bool", 1),
        ("date", "2025-02-29"),
        ("list", {}),
        ("unknown", "x"),
    ],
)
def test_invalid_fact(db, sheet, kind, value):
    row, _, run = sheet
    with pytest.raises(DBAPIError):
        db.add(fact(row, run, kind, value))
        db.flush()


def test_history_and_latest_pointer(db, sheet):
    row, column, run = sheet
    recipe = db.get(RecipeVersion, (column.workspace_id, column.recipe_version_hash))
    assert recipe.content_hash == content_hash(recipe.spec)
    criterion = RecipeVersion(spec={"formula": "size >= 50", "depends_on": ["size"]})
    db.add(criterion)
    db.flush()
    db.add(
        ReasoningColumn(
            table_id=row.table_id,
            name="Fit",
            recipe_version_hash=criterion.content_hash,
        )
    )
    db.flush()
    for size in (40, 60):
        evidence = fact(row, run, "number", size)
        db.add(evidence)
        db.flush()
        result = CellRun(
            table_id=row.table_id,
            row_id=row.id,
            column_id=column.id,
            recipe_version_hash=recipe.content_hash,
            input_hash=content_hash(size),
            evidence_ids=[evidence.id],
            value=size,
            mode="refresh",
            cost="0.001",
        )
        db.add(result)
        db.flush()
        assert (
            db.scalar(
                select(Cell.latest_run_id).filter_by(row_id=row.id, column_id=column.id)
            )
            == result.id
        )

    history = db.scalars(
        select(CellRun).filter_by(row_id=row.id).order_by(CellRun.id)
    ).all()
    assert [r.value for r in history] == [40, 60]
    assert [db.get(Evidence, r.evidence_ids[0]).value for r in history] == [40, 60]

    for model, changes in [
        (Evidence, {"quote": "edited"}),
        (CellRun, {"cost": 5}),
        (RecipeVersion, {"spec": {}}),
    ]:
        for stmt in (update(model).values(**changes), delete(model)):
            with (
                pytest.raises(DBAPIError, match="immutable history"),
                db.begin_nested(),
            ):
                key = {
                    Evidence: Evidence.id == evidence.id,
                    CellRun: CellRun.id == result.id,
                    RecipeVersion: RecipeVersion.content_hash == recipe.content_hash,
                }[model]
                db.execute(stmt.where(key))


def test_mutating_pending_recipe_rejected(db):
    recipe = RecipeVersion(spec={"tools": ["search"]})
    recipe.spec["tools"].append("fetch")
    db.add(recipe)
    with pytest.raises(ValueError, match="changed after hashing"):
        db.flush()
