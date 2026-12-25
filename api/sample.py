"""Install a reviewed local snapshot. No upload or external fetch is involved."""

import json
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from api.auth import Database
from api.columns import version
from api.contracts import TableCreated
from api.versions import materialize
from shared.samples import samples
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1")
FILE = Path(__file__).resolve().parents[1] / "samples" / "researched-companies.json"


@router.post("/tables/sample", response_model=TableCreated)
def open_sample(db: Database):
    """Open this workspace's sample, installing its saved answers and proof on first use."""
    # Serialize first opens across tabs and processes. Deletion removes the archive too.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 1))"),
        {"key": f"sample:{workspace_id(db)}"},
    )
    if existing := db.scalar(samples(db)):
        return {"table_id": existing}
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        researched_on = date.fromisoformat(data["researched_on"]).isoformat()
        recipes = set()
        for recipe in data["recipes"]:
            digest = version(db, recipe["spec"])
            if digest != recipe.get("content_hash", recipe.get("hash")):
                raise ValueError
            recipes.add(digest)
        for column in data["definition"]["columns"]:
            for rule in [column, *column["segment_rules"]]:
                if rule["recipe_version_hash"] not in recipes:
                    raise ValueError
        if not any(batch["proof"] for batch in data["batches"]):
            raise ValueError
        for batch in data["batches"]:
            for cell in batch["cells"]:
                if cell["recipe_version_hash"] not in recipes:
                    raise ValueError
        return materialize(
            db,
            data["name"],
            data["definition"],
            data["batches"],
            sample_on=researched_on,
        )
    except (OSError, KeyError, TypeError, ValueError):
        db.rollback()
        raise HTTPException(503, "The sample table is unavailable right now.") from None
