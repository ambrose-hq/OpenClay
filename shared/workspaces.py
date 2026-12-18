"""Bind one request or one claimed job to a workspace, including provider calls."""

from contextlib import contextmanager

from sqlalchemy import event
from sqlalchemy.orm import Session, with_loader_criteria

from shared.models import RecipeVersion, WorkspaceOwned

DEFAULT_WORKSPACE = 1


def workspace_id(db):
    return db.info.get("workspace_id", DEFAULT_WORKSPACE)


@contextmanager
def workspace_scope(db, wid):
    previous = db.info.get("workspace_id")
    if previous is not None and previous != wid:
        raise RuntimeError("Cannot change workspace in a scoped session")
    db.info["workspace_id"] = wid
    try:
        yield
    finally:
        if previous is None:
            db.info.pop("workspace_id")


@event.listens_for(Session, "do_orm_execute")
def restrict_queries(state):
    wid = state.session.info.get("workspace_id")
    if wid is not None and (state.is_select or state.is_update or state.is_delete):
        state.statement = state.statement.options(
            with_loader_criteria(
                WorkspaceOwned,
                lambda model: model.workspace_id == wid,
                include_aliases=True,
                propagate_to_loaders=False,
            )
        )


@event.listens_for(Session, "before_flush")
def assign_workspace(db, flush_context, instances):
    wid = db.info.get("workspace_id")
    if wid is None:
        return
    for obj in db.new | db.dirty | db.deleted:
        if isinstance(obj, WorkspaceOwned):
            if obj.workspace_id is None and obj in db.new:
                obj.workspace_id = wid
            elif obj.workspace_id != wid:
                raise ValueError("Workspace mismatch")


def recipe_spec(db, version):
    return db.get(RecipeVersion, (workspace_id(db), version)).spec
