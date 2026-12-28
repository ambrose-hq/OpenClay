"""The people who run the server invite companies. Each gets its own workspace."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from api.auth import Database, emails
from api.paging import Paging
from api.signin import Mailbox, SessionUser, deliver, hosted
from shared.models import CustomerInvite, InviteRequest


def admin(caller: SessionUser, request: Request):
    # A company's own sign-in provider must never vouch for an admin.
    if not caller["admin"] or request.state.company:
        raise HTTPException(403, "Only the people who run this server can do this")


router = APIRouter(prefix="/v1", dependencies=[Depends(hosted), Depends(admin)])
public = APIRouter(prefix="/v1", dependencies=[Depends(hosted)])
WAITING = 20_000


class NewCustomer(Mailbox):
    company: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00\r\n]+$"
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
    db.execute(delete(InviteRequest).filter_by(email=body.email))
    # Saves the invitation only if the email goes out.
    return deliver(db, body.email, company=body.company)


@router.post("/customers/cancel", status_code=204)
def cancel_customer(body: Mailbox, db: Database):
    if not db.execute(
        delete(CustomerInvite).filter_by(email=body.email, joined_at=None)
    ).rowcount:
        raise HTTPException(404, "No unused invitation for this address")
    db.commit()


class Ask(Mailbox):
    wants: str = Field("", max_length=300)


class Asked(BaseModel):
    email: str
    wants: str
    asked_at: datetime


@public.post("/invite-requests", status_code=204)
def request_invite(body: Ask, db: Database):
    if not emails("OPENCLAY_ADMIN_EMAILS"):
        raise HTTPException(404, "This server takes no requests")
    if db.scalar(select(func.count()).select_from(InviteRequest)) >= WAITING:
        raise HTTPException(429, "Too many requests are waiting. Try again later")
    # The first request stays, because anyone can type someone else's address here.
    # The reply never says who has asked.
    db.execute(
        insert(InviteRequest)
        .values(
            email=body.email,
            wants=body.wants.replace("\x00", "").strip(),
            asked_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing()
    )
    db.commit()


@router.get("/invite-requests", response_model=list[Asked])
def list_invite_requests(db: Database, page: Paging):
    query = select(InviteRequest).order_by(
        InviteRequest.asked_at.desc(), InviteRequest.email
    )
    return page.trim([vars(row) for row in db.scalars(page.query(query))])


@router.post("/invite-requests/decline", status_code=204)
def decline_invite_request(body: Mailbox, db: Database):
    if not db.execute(delete(InviteRequest).filter_by(email=body.email)).rowcount:
        raise HTTPException(404, "No request from this address")
    db.commit()
