"""PostgreSQL storage for tables, versioned recipes and immutable observations."""

from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base
from shared.hashing import content_hash


class Table(Base):
    __tablename__ = "tables"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    row_key_field: Mapped[str]
    key_type: Mapped[str] = mapped_column(default="text")
    input_fields: Mapped[list] = mapped_column(JSONB, default=list)
    __table_args__ = (CheckConstraint("key_type IN ('text', 'domain')"),)


class Row(Base):
    __tablename__ = "rows"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("tables.id"))
    row_key: Mapped[str]
    inputs: Mapped[dict] = mapped_column(JSONB)
    segment_tags: Mapped[list] = mapped_column(JSONB, default=list)
    __table_args__ = (
        UniqueConstraint("table_id", "row_key"),
        UniqueConstraint("table_id", "id"),
    )


class RecipeVersion(Base):
    __tablename__ = "recipe_versions"
    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    spec: Mapped[dict] = mapped_column(JSONB)

    def __init__(self, spec: dict):
        self.content_hash = content_hash(spec)
        self.spec = spec


@event.listens_for(RecipeVersion, "before_insert")
def check_recipe_hash(mapper, connection, recipe):
    if content_hash(recipe.spec) != recipe.content_hash:
        raise ValueError("Recipe spec changed after hashing")


class Column(Base):
    __tablename__ = "columns"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("tables.id"))
    name: Mapped[str]
    params: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    segment_rules: Mapped[list] = mapped_column(JSONB, server_default="[]")
    kind: Mapped[str]
    recipe_version_hash: Mapped[str] = mapped_column(
        ForeignKey("recipe_versions.content_hash")
    )
    __mapper_args__: ClassVar[dict] = {
        "polymorphic_on": "kind",
        "polymorphic_abstract": True,
    }
    __table_args__ = (
        UniqueConstraint("table_id", "id"),
        UniqueConstraint("table_id", "name"),
        CheckConstraint("kind IN ('research', 'reasoning')"),
    )


class ResearchColumn(Column):
    """The versioned spec owns the prompt, tools, providers, model and output fact keys."""

    __mapper_args__: ClassVar[dict] = {"polymorphic_identity": "research"}


class ReasoningColumn(Column):
    """The versioned spec owns the formula or prompt and its named dependencies."""

    __mapper_args__: ClassVar[dict] = {"polymorphic_identity": "reasoning"}


class Scenario(Base):
    __tablename__ = "scenarios"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("tables.id"))
    name: Mapped[str]
    versions: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(default="draft")
    __table_args__ = (CheckConstraint("status IN ('draft','applied')"),)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("tables.id"))
    scenario_id: Mapped[int | None] = mapped_column(ForeignKey("scenarios.id"))
    scope: Mapped[dict] = mapped_column(JSONB)
    budget: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    status: Mapped[str] = mapped_column(default="pending")
    checkpoint: Mapped[dict] = mapped_column(JSONB, default=dict)
    __table_args__ = (
        CheckConstraint("budget >= 0"),
        UniqueConstraint("table_id", "id"),
    )


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    row_id: Mapped[int]
    fact_key: Mapped[str]
    value_type: Mapped[str]
    value: Mapped[object] = mapped_column(JSONB)
    source_url: Mapped[str]
    quote: Mapped[str]
    provider: Mapped[str]
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    research_run_id: Mapped[int]
    __table_args__ = (
        ForeignKeyConstraint(["table_id", "row_id"], ["rows.table_id", "rows.id"]),
        ForeignKeyConstraint(
            ["table_id", "research_run_id"], ["runs.table_id", "runs.id"]
        ),
        Index("ix_evidence_facts", "row_id", "fact_key", "fetched_at"),
        CheckConstraint(
            "cost >= 0 AND btrim(source_url) <> '' AND btrim(provider) <> ''"
        ),
        CheckConstraint(
            """
            CASE value_type
              WHEN 'number' THEN jsonb_typeof(value) = 'number'
              WHEN 'bool' THEN jsonb_typeof(value) = 'boolean'
              WHEN 'string' THEN jsonb_typeof(value) = 'string'
              WHEN 'list' THEN jsonb_typeof(value) = 'array'
              WHEN 'date' THEN jsonb_typeof(value) = 'string'
                AND (value #>> '{}') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                AND (value #>> '{}')::date IS NOT NULL
              ELSE false
            END
        """,
            name="typed_fact",
        ),
    )


class CellRun(Base):
    scenario_id: Mapped[int | None] = mapped_column(
        ForeignKey("scenarios.id"), index=True
    )
    __tablename__ = "cell_runs"
    segment: Mapped[str | None]
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    row_id: Mapped[int]
    column_id: Mapped[int]
    recipe_version_hash: Mapped[str] = mapped_column(
        ForeignKey("recipe_versions.content_hash")
    )
    input_hash: Mapped[str] = mapped_column(String(64))
    value: Mapped[object] = mapped_column(JSONB)
    evidence_ids: Mapped[list] = mapped_column(JSONB, default=list)
    mode: Mapped[str]
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    model: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    __table_args__ = (
        ForeignKeyConstraint(["table_id", "row_id"], ["rows.table_id", "rows.id"]),
        ForeignKeyConstraint(
            ["table_id", "column_id"], ["columns.table_id", "columns.id"]
        ),
        UniqueConstraint("row_id", "column_id", "id"),
        Index("ix_cell_inputs", "row_id", "column_id", "input_hash"),
        CheckConstraint("mode IN ('replay','refresh','formula') AND cost >= 0"),
        CheckConstraint("jsonb_typeof(evidence_ids) = 'array'"),
    )


class Cell(Base):
    __tablename__ = "cells"
    row_id: Mapped[int] = mapped_column(primary_key=True)
    column_id: Mapped[int] = mapped_column(primary_key=True)
    latest_run_id: Mapped[int]
    __table_args__ = (
        ForeignKeyConstraint(
            ["row_id", "column_id", "latest_run_id"],
            ["cell_runs.row_id", "cell_runs.column_id", "cell_runs.id"],
        ),
    )


class ResponseCache(Base):
    __tablename__ = "response_cache"
    request_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    hits: Mapped[int] = mapped_column(server_default="0")
    provider: Mapped[str | None]
    response: Mapped[bytes]
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    ttl_seconds: Mapped[int]
    __table_args__ = (CheckConstraint("ttl_seconds >= 0 AND cost >= 0"),)


class ProviderKey(Base):
    __tablename__ = "provider_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(unique=True)
    ciphertext: Mapped[bytes] = mapped_column(deferred=True)


class Job(Base):
    __tablename__ = "jobs"
    reason: Mapped[str | None]
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    row_id: Mapped[int] = mapped_column(ForeignKey("rows.id"))
    column_id: Mapped[int] = mapped_column(ForeignKey("columns.id"))
    input_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(default="pending")
    __table_args__ = (
        UniqueConstraint("run_id", "column_id", "row_id"),
        Index("ix_jobs_ready", "run_id", "status", "id"),
    )


class Receipt(Base):
    """Durable dispatch intent, then replayable result, independent of the job transaction."""

    __tablename__ = "receipts"
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), primary_key=True)
    step: Mapped[str] = mapped_column(primary_key=True)
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    result: Mapped[dict | None] = mapped_column(JSONB)


class CellRunEvidence(Base):
    __tablename__ = "cell_run_evidence"
    cell_run_id: Mapped[int] = mapped_column(
        ForeignKey("cell_runs.id"), primary_key=True
    )
    evidence_id: Mapped[int] = mapped_column(
        ForeignKey("evidence.id"), primary_key=True
    )
