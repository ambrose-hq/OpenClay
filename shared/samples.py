"""Use the inert run that owns the sample proof as the table's lifetime marker."""

from sqlalchemy import select

from shared.models import Run
from shared.workspaces import workspace_id


def samples(db):
    date = Run.scope["sample_researched_on"].astext
    return select(Run.table_id, date).where(
        Run.workspace_id == workspace_id(db),
        Run.scope["archive"].as_boolean().is_(True),
        date.is_not(None),
    )


def sample_date(db, table_id):
    record = db.execute(samples(db).where(Run.table_id == table_id)).first()
    return record[1] if record else None
