import os

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import DeclarativeBase, Session


class Base(DeclarativeBase):
    pass


def database_url():
    if url := os.getenv("DATABASE_URL"):
        return url
    return URL.create(
        "postgresql+psycopg",
        username="openclay",
        password=os.getenv("POSTGRES_PASSWORD"),
        host="postgres",
        database="openclay",
    )


workers = max(1, min(32, int(os.getenv("OPENCLAY_WORKERS", "8"))))
engine = create_engine(database_url(), pool_pre_ping=True, pool_size=2 * workers + 2)


def get_session():
    with Session(engine) as session:
        yield session
