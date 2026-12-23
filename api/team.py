"""Owners see and remove workspace members and pending invitations."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, update

from api.auth import Database, Owner
from api.paging import Paging
from api.signin import Mailbox, hosted
from shared.models import Membership, SignInLink, User

router = APIRouter(prefix="/v1", dependencies=[Depends(hosted)])


class Member(BaseModel):
    user_id: int
    email: str
    role: str


class PendingInvite(BaseModel):
    email: str
    expires_at: datetime


def withdraw(db, wid, email):
    # Expire rather than delete, so cancelling does not reset the one-minute send limit.
    return db.execute(
        update(SignInLink)
        .where(
            SignInLink.workspace_id == wid,
            SignInLink.email == email,
            SignInLink.expires_at > func.now(),
        )
        .values(expires_at=func.now())
    ).rowcount


@router.get("/members", response_model=list[Member])
def list_members(db: Database, caller: Owner, page: Paging):
    query = (
        select(User.id.label("user_id"), User.email, Membership.role)
        .join(Membership)
        .where(Membership.workspace_id == caller["workspace_id"])
        .order_by(User.id)
    )
    return page.trim([dict(r) for r in db.execute(page.query(query)).mappings()])


@router.delete("/members/{user_id}", status_code=204)
def remove_member(user_id: int, db: Database, caller: Owner):
    wid = caller["workspace_id"]
    membership = db.get(Membership, (wid, user_id), with_for_update=True)
    if membership is None:
        raise HTTPException(404, "Unknown member")
    if membership.role == "owner":
        raise HTTPException(409, "An owner cannot be removed")
    # An unused invitation would let them straight back in.
    withdraw(db, wid, db.get(User, user_id).email)
    # Their sessions, access keys and connected agents are deleted with it.
    db.delete(membership)
    db.commit()


@router.get("/invites", response_model=list[PendingInvite])
def list_invites(db: Database, caller: Owner, page: Paging):
    query = (
        select(SignInLink.email, SignInLink.expires_at)
        .where(
            SignInLink.workspace_id == caller["workspace_id"],
            SignInLink.expires_at > func.now(),
        )
        .order_by(SignInLink.email)
    )
    return page.trim([dict(r) for r in db.execute(page.query(query)).mappings()])


@router.post("/invites/cancel", status_code=204)
def cancel_invite(body: Mailbox, db: Database, caller: Owner):
    if not withdraw(db, caller["workspace_id"], body.email):
        raise HTTPException(404, "No pending invitation for this address")
    db.commit()
