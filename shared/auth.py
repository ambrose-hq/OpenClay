"""Opaque, revocable credentials. Only the digest and a display suffix are stored."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from shared.models import AccessKey


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db, workspace_id, user_id, *, kind, name="", company=False):
    session = kind == "session"
    token = ("ocs_" if session else "ock_") + secrets.token_urlsafe(32)
    key = AccessKey(
        user_id=user_id,
        workspace_id=workspace_id,
        name=name,
        kind=kind,
        company=company,
        digest=digest(token),
        suffix=token[-4:],
        expires_at=datetime.now(UTC) + timedelta(hours=12) if session else None,
    )
    db.add(key)
    db.flush()
    return token


def bootstrap():
    """Create the first owner locally, without exposing a public setup route."""
    import argparse

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from shared.db import engine
    from shared.models import Membership, User, Workspace
    from shared.workspaces import DEFAULT_WORKSPACE

    parser = argparse.ArgumentParser(description="Issue a local owner session")
    parser.add_argument("email")
    email = parser.parse_args().email.strip().lower()
    if email.count("@") != 1 or not all(email.split("@")):
        parser.error("Supply an owner email")
    with Session(engine) as db, db.begin():
        db.get(Workspace, DEFAULT_WORKSPACE, with_for_update=True)
        user = db.scalar(select(User).filter_by(email=email))
        if not user:
            user = User(email=email)
            db.add(user)
            db.flush()
        membership = db.get(Membership, (DEFAULT_WORKSPACE, user.id))
        if not membership:
            if db.scalar(
                select(Membership.user_id).filter_by(workspace_id=DEFAULT_WORKSPACE)
            ):
                parser.error("Use an existing owner of the default workspace")
            membership = Membership(
                workspace_id=DEFAULT_WORKSPACE, user_id=user.id, role="owner"
            )
            db.add(membership)
            db.flush()
        if membership.role != "owner":
            parser.error("Use an existing owner of the default workspace")
        token = issue_token(db, DEFAULT_WORKSPACE, user.id, kind="session")
    print(token)


if __name__ == "__main__":
    bootstrap()
