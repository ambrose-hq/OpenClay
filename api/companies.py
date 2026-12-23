"""A workspace's current observations, independent of source tables."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from sqlalchemy import delete, select

from api.auth import Database, Owner
from api.notes import canonical
from shared.memory import observations
from shared.models import AccountNote, CompanyFact
from shared.sandbox import enabled
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1/companies")


@router.get("/{domain}")
def read_company(domain: str, db: Database) -> dict:
    """Read the latest answer for each question in the active mode and the workspace note."""
    name = canonical(domain)
    note = db.scalar(
        select(AccountNote.text).filter_by(domain=name, workspace_id=workspace_id(db))
    )
    now = datetime.now(UTC)
    facts = []
    for fact in db.scalars(
        observations(db, enabled(db)).where(CompanyFact.domain == name)
    ):
        facts.append(
            {
                "question_hash": fact.question_hash,
                "fact_key": fact.fact_key,
                "value_type": fact.value_type,
                "value": fact.value,
                "source_url": fact.source_url,
                "quote": fact.quote,
                "provider": fact.provider,
                "model": fact.model,
                "verification": fact.verification,
                "fetched_at": fact.fetched_at,
                "age_days": max(0, (now - fact.fetched_at).days),
                "original_cost": str(fact.cost),
                "corrected": fact.kind == "corrected",
                "test_mode": fact.test_mode,
            }
        )
    if not facts and note is None:
        raise HTTPException(404, "Unknown company")
    return {"domain": name, "note": note, "facts": facts}


@router.delete("/{domain}/memory", status_code=204)
def forget_company(domain: str, db: Database, owner: Owner):
    """Forget company facts across both modes. Saved notes and table history are independent."""
    name = canonical(domain)
    result = db.execute(
        delete(CompanyFact).where(
            CompanyFact.workspace_id == workspace_id(db), CompanyFact.domain == name
        )
    )
    if not result.rowcount:
        raise HTTPException(404, "Unknown company memory")
    db.commit()
