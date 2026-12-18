import os

import pytest
from sqlalchemy.orm import Session


@pytest.fixture
def db():
    """Roll back even commits performed by API handlers during a test."""
    if not (os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_PASSWORD")):
        pytest.skip(
            "Run in Compose or set DATABASE_URL to a migrated PostgreSQL database"
        )
    from shared.db import engine

    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            with Session(
                connection, join_transaction_mode="create_savepoint"
            ) as session:
                yield session
        finally:
            transaction.rollback()


@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient

    from api.limits import buckets
    from api.main import app
    from shared.db import get_session

    buckets.clear()
    app.dependency_overrides[get_session] = lambda: db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_session)
