"""The people who run the server invite companies. Each gets its own workspace."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from api.auth import Database
from api.paging import Paging
from api.signin import Mailbox, SessionUser, deliver, hosted
from shared.models import CustomerInvite


def admin(caller: SessionUser, request: Request):
    # A company's own sign-in provider must never vouch for an admin.
    if not caller["admin"] or request.state.company:
        raise HTTPException(403, "Only the people who run this server can do this")


router = APIRouter(prefix="/v1", dependencies=[Depends(hosted), Depends(admin)])


class NewCustomer(Mailbox):
    company: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\r\n]+$"
        ),
    ]


class Customer(BaseModel):
    email: str
    company: str
    sent_at: datetime
    joined_at: datetime | None


@router.get("/customers", response_model=list[Customer])
def list_customers(db: Database, page: Paging):
    query = select(CustomerInvite).order_by(
        CustomerInvite.joined_at.is_not(None),
        CustomerInvite.sent_at.desc(),
        CustomerInvite.email,
    )
    return page.trim([vars(row) for row in db.scalars(page.query(query))])


@router.post("/customers", status_code=202)
def invite_customer(body: NewCustomer, db: Database):
    now = datetime.now(UTC)
    new = db.scalar(
        insert(CustomerInvite)
        .values(email=body.email, company=body.company, sent_at=now)
        .on_conflict_do_nothing()
        .returning(CustomerInvite.email)
    )
    if not new:
        row = db.get(CustomerInvite, body.email, with_for_update=True)
        if row is None:
            raise HTTPException(409, "This invitation was just cancelled. Try again")
        if row.joined_at:
            raise HTTPException(409, f"This person has already joined {row.company}")
        if row.sent_at > now - timedelta(minutes=1):
            raise HTTPException(429, "Wait a minute before sending it again")
        row.company, row.sent_at = body.company, now
    # Saves the invitation only if the email goes out.
    return deliver(db, body.email, company=body.company)


@router.post("/customers/cancel", status_code=204)
def cancel_customer(body: Mailbox, db: Database):
    if not db.execute(
        delete(CustomerInvite).filter_by(email=body.email, joined_at=None)
    ).rowcount:
        raise HTTPException(404, "No unused invitation for this address")
    db.commit()
