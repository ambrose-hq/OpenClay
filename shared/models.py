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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base
from shared.hashing import content_hash


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]

    test_mode: Mapped[bool] = mapped_column(server_default="false")
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspaces.id"), index=True
    )
    monthly_cap: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    __table_args__ = (
        CheckConstraint(
            "(parent_id IS NULL) = (monthly_cap IS NULL) AND monthly_cap >= 0",
            name="client_cap",
        ),
        UniqueConstraint("parent_id", "id", name="client_parent"),
    )


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(unique=True)
    google_subject: Mapped[str | None] = mapped_column(unique=True)


class SignInLink(Base):
    """Before sign-in only invitations belong to a workspace."""

    __tablename__ = "sign_in_links"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(index=True)
    workspace_id: Mapped[int | None]
    inviter_id: Mapped[int | None]
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "inviter_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("(workspace_id IS NULL) = (inviter_id IS NULL)"),
    )


class CustomerInvite(Base):
    """A company invited by the people who run the server. It gets its own workspace."""

    __tablename__ = "customer_invites"
    email: Mapped[str] = mapped_column(primary_key=True)
    company: Mapped[str]
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InviteRequest(Base):
    """Someone who asked for an invitation on the website."""

    __tablename__ = "invite_requests"
    email: Mapped[str] = mapped_column(primary_key=True)
    wants: Mapped[str]
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Membership(Base):
    __tablename__ = "memberships"
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    role: Mapped[str]
    __table_args__ = (CheckConstraint("role IN ('owner', 'member')"),)


class AccessKey(Base):
    __tablename__ = "access_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int]
    user_id: Mapped[int]
    kind: Mapped[str]
    name: Mapped[str]
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    suffix: Mapped[str] = mapped_column(String(4))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Started by the company's own provider. It opens this workspace and no other.
    company: Mapped[bool] = mapped_column(server_default="false")
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("kind IN ('session','access')"),
        CheckConstraint("kind != 'session' OR expires_at IS NOT NULL"),
    )


class WorkspaceOwned:
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id"), server_default="1"
    )


def workspace_ref(field, parent):
    return ForeignKeyConstraint(
        ["workspace_id", field], [f"{parent}.workspace_id", f"{parent}.id"]
    )


class Table(WorkspaceOwned, Base):
    __tablename__ = "tables"
    incoming_hash: Mapped[str | None] = mapped_column(String(64))
    incoming_mapping: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    auto_error: Mapped[str | None]
    auto_settings: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    row_key_field: Mapped[str]
    key_type: Mapped[str] = mapped_column(default="text")
    input_fields: Mapped[list] = mapped_column(JSONB, default=list)
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        CheckConstraint("key_type IN ('text', 'domain')"),
    )


class ColumnGroup(WorkspaceOwned, Base):
    __tablename__ = "column_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    recipe: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)


class TableView(WorkspaceOwned, Base):
    __tablename__ = "table_views"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    name: Mapped[str]
    query: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("table_id", "name"),
    )


class Row(WorkspaceOwned, Base):
    __tablename__ = "rows"
    pending_inputs: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    auto_pending: Mapped[bool] = mapped_column(server_default="false")
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    row_key: Mapped[str]
    inputs: Mapped[dict] = mapped_column(JSONB)
    segment_tags: Mapped[list] = mapped_column(JSONB, default=list)
    __table_args__ = (
        workspace_ref("table_id", "tables"),
        UniqueConstraint("workspace_id", "id"),
        Index(
            "ix_rows_auto_pending",
            "table_id",
            "id",
            postgresql_where=text("auto_pending"),
        ),
        Index("ix_rows_pending_inputs", "table_id", postgresql_where=text("pending_inputs IS NOT NULL")),
        UniqueConstraint("table_id", "row_key"),
        UniqueConstraint("table_id", "id"),
    )


class RecipeVersion(WorkspaceOwned, Base):
    __tablename__ = "recipe_versions"
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True, server_default="1"
    )
    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    spec: Mapped[dict] = mapped_column(JSONB)

    def __init__(self, spec: dict):
        self.content_hash = content_hash(spec)
        self.spec = spec


@event.listens_for(RecipeVersion, "before_insert")
def check_recipe_hash(mapper, connection, recipe):
    if content_hash(recipe.spec) != recipe.content_hash:
        raise ValueError("Recipe spec changed after hashing")


class Column(WorkspaceOwned, Base):
    __tablename__ = "columns"
    run_if: Mapped[str | None] = mapped_column(String(2000))
    hidden: Mapped[bool] = mapped_column(server_default="false")
    position: Mapped[int | None]
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    name: Mapped[str]
    params: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    segment_rules: Mapped[list] = mapped_column(JSONB, server_default="[]")
    kind: Mapped[str]
    recipe_version_hash: Mapped[str] = mapped_column(String(64))
    __mapper_args__: ClassVar[dict] = {
        "polymorphic_on": "kind",
        "polymorphic_abstract": True,
    }
    __table_args__ = (
        workspace_ref("table_id", "tables"),
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "recipe_version_hash"],
            ["recipe_versions.workspace_id", "recipe_versions.content_hash"],
        ),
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


class Scenario(WorkspaceOwned, Base):
    __tablename__ = "scenarios"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    name: Mapped[str]
    versions: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(default="draft")
    __table_args__ = (
        workspace_ref("table_id", "tables"),
        UniqueConstraint("workspace_id", "id"),
        CheckConstraint("status IN ('draft','applied')"),
    )


class Run(WorkspaceOwned, Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    scenario_id: Mapped[int | None]
    scope: Mapped[dict] = mapped_column(JSONB)
    budget: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    status: Mapped[str] = mapped_column(default="pending")
    checkpoint: Mapped[dict] = mapped_column(JSONB, default=dict)
    __table_args__ = (
        workspace_ref("table_id", "tables"),
        workspace_ref("scenario_id", "scenarios"),
        UniqueConstraint("workspace_id", "id"),
        CheckConstraint("budget >= 0"),
        UniqueConstraint("table_id", "id"),
    )


class CompanyFact(WorkspaceOwned, Base):
    """An independent observation. Source-table IDs must not cascade into this history."""

    __tablename__ = "company_facts"
    id: Mapped[int] = mapped_column(primary_key=True)
    domain: Mapped[str]
    question_hash: Mapped[str] = mapped_column(String(64))
    fact_key: Mapped[str]
    value_type: Mapped[str]
    value: Mapped[object] = mapped_column(JSONB)
    source_url: Mapped[str]
    quote: Mapped[str]
    provider: Mapped[str]
    model: Mapped[str | None]
    verification: Mapped[dict | None] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    test_mode: Mapped[bool]
    kind: Mapped[str]
    correction_id: Mapped[int | None] = mapped_column(unique=True)
    __table_args__ = (
        Index(
            "ix_company_question",
            "workspace_id",
            "domain",
            "question_hash",
            "fetched_at",
        ),
        CheckConstraint(
            "(kind='researched' AND correction_id IS NULL) OR (kind='corrected' AND correction_id IS NOT NULL)"
        ),
        CheckConstraint("cost>=0"),
    )


class Evidence(WorkspaceOwned, Base):
    company_fact_id: Mapped[int | None]
    from_memory: Mapped[bool] = mapped_column(server_default="false")
    __tablename__ = "evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    row_id: Mapped[int]
    verification: Mapped[dict | None] = mapped_column(JSONB)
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
        workspace_ref("table_id", "tables"),
        UniqueConstraint("workspace_id", "id"),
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


class CellRun(WorkspaceOwned, Base):
    change: Mapped[dict | None] = mapped_column(JSONB)

    @property
    def corrected(self):
        return (self.change or {}).get("kind") == "user_correction"

    scenario_id: Mapped[int | None] = mapped_column(index=True)
    __tablename__ = "cell_runs"
    segment: Mapped[str | None]
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    row_id: Mapped[int]
    column_id: Mapped[int]
    recipe_version_hash: Mapped[str] = mapped_column(String(64))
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
        workspace_ref("table_id", "tables"),
        workspace_ref("scenario_id", "scenarios"),
        UniqueConstraint("workspace_id", "id"),
        Index("ix_cell_runs_workspace_table", "workspace_id", "table_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "recipe_version_hash"],
            ["recipe_versions.workspace_id", "recipe_versions.content_hash"],
        ),
        ForeignKeyConstraint(["table_id", "row_id"], ["rows.table_id", "rows.id"]),
        ForeignKeyConstraint(
            ["table_id", "column_id"], ["columns.table_id", "columns.id"]
        ),
        UniqueConstraint("row_id", "column_id", "id"),
        Index("ix_cell_inputs", "row_id", "column_id", "input_hash"),
        CheckConstraint("mode IN ('replay','refresh','formula') AND cost >= 0"),
        CheckConstraint("jsonb_typeof(evidence_ids) = 'array'"),
    )


class Cell(WorkspaceOwned, Base):
    __tablename__ = "cells"
    row_id: Mapped[int] = mapped_column(primary_key=True)
    column_id: Mapped[int] = mapped_column(primary_key=True)
    latest_run_id: Mapped[int]
    __table_args__ = (
        workspace_ref("latest_run_id", "cell_runs"),
        Index("ix_cells_latest_workspace", "latest_run_id", "workspace_id"),
        ForeignKeyConstraint(
            ["row_id", "column_id", "latest_run_id"],
            ["cell_runs.row_id", "cell_runs.column_id", "cell_runs.id"],
        ),
    )


class ResponseCache(WorkspaceOwned, Base):
    __tablename__ = "response_cache"
    model: Mapped[str | None]
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True, server_default="1"
    )
    request_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    hits: Mapped[int] = mapped_column(server_default="0")
    provider: Mapped[str | None]
    response: Mapped[bytes]
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    ttl_seconds: Mapped[int]
    __table_args__ = (CheckConstraint("ttl_seconds >= 0 AND cost >= 0"),)


class ProviderKey(WorkspaceOwned, Base):
    __tablename__ = "provider_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str]
    __table_args__ = (UniqueConstraint("workspace_id", "provider"),)
    ciphertext: Mapped[bytes] = mapped_column(deferred=True)


class Job(WorkspaceOwned, Base):
    __tablename__ = "jobs"
    reason: Mapped[str | None]
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int]
    row_id: Mapped[int]
    column_id: Mapped[int]
    input_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(default="pending")
    __table_args__ = (
        workspace_ref("run_id", "runs"),
        workspace_ref("row_id", "rows"),
        workspace_ref("column_id", "columns"),
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("run_id", "column_id", "row_id"),
        Index("ix_jobs_ready", "run_id", "status", "id"),
    )


class Receipt(WorkspaceOwned, Base):
    """Durable dispatch intent, then replayable result, independent of the job transaction."""

    __tablename__ = "receipts"
    __table_args__ = (
        workspace_ref("job_id", "jobs"),
        Index("ix_receipts_workspace", "workspace_id"),
    )
    job_id: Mapped[int] = mapped_column(primary_key=True)
    step: Mapped[str] = mapped_column(primary_key=True)
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    result: Mapped[dict | None] = mapped_column(JSONB)


class CellRunEvidence(WorkspaceOwned, Base):
    __tablename__ = "cell_run_evidence"
    __table_args__ = (
        workspace_ref("cell_run_id", "cell_runs"),
        workspace_ref("evidence_id", "evidence"),
        Index("ix_cell_run_evidence_workspace", "workspace_id"),
        Index("ix_cell_run_evidence_evidence", "evidence_id", "workspace_id"),
    )
    cell_run_id: Mapped[int] = mapped_column(primary_key=True)
    evidence_id: Mapped[int] = mapped_column(primary_key=True)


class OAuthClient(Base):
    """Public registration is independent of workspace consent."""

    __tablename__ = "oauth_clients"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    redirects: Mapped[list] = mapped_column(JSONB)
    method: Mapped[str]
    secret_digest: Mapped[str | None]
    refresh: Mapped[bool]
    # Anyone can register an app. Empty once someone has allowed it.
    unused_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )


class OAuthGrant(Base):
    """One workspace consent, then a single-use code and a rotating token family."""

    __tablename__ = "oauth_grants"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int]
    user_id: Mapped[int]
    client_id: Mapped[str] = mapped_column(ForeignKey("oauth_clients.id"))
    redirect_uri: Mapped[str]
    resource: Mapped[str]
    state: Mapped[str | None]
    challenge: Mapped[str]
    session_digest: Mapped[str]
    consent_digest: Mapped[str | None] = mapped_column(unique=True)
    code_digest: Mapped[str | None] = mapped_column(unique=True)
    access_digest: Mapped[str | None] = mapped_column(unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("workspace_id", "id"),
    )


class OAuthRefresh(Base):
    __tablename__ = "oauth_refresh"
    digest: Mapped[str] = mapped_column(primary_key=True)
    workspace_id: Mapped[int]
    grant_id: Mapped[int] = mapped_column(index=True)
    used: Mapped[bool] = mapped_column(default=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "grant_id"],
            ["oauth_grants.workspace_id", "oauth_grants.id"],
            ondelete="CASCADE",
        ),
    )


class Event(WorkspaceOwned, Base):
    __tablename__ = "events"
    signal_key: Mapped[str | None] = mapped_column(String(64))
    signal_source: Mapped[dict | None] = mapped_column(JSONB)
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    __table_args__ = (
        CheckConstraint("type IN ('run.finished','run.paused','alert.raised')"),
        CheckConstraint("jsonb_typeof(payload) = 'object'"),
        UniqueConstraint("workspace_id", "id", name="event_workspace"),
        UniqueConstraint("workspace_id", "signal_key", name="uq_workspace_signal"),
        Index("ix_events_workspace_id", "workspace_id", "id"),
    )


class Integration(WorkspaceOwned, Base):
    __tablename__ = "integrations"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str]
    ciphertext: Mapped[bytes] = mapped_column(deferred=True)
    suffix: Mapped[str] = mapped_column(String(4))
    events: Mapped[list] = mapped_column(JSONB)
    __table_args__ = (
        UniqueConstraint("workspace_id", "provider"),
        UniqueConstraint("workspace_id", "id"),
        CheckConstraint("provider IN ('hubspot','salesforce','slack','pipedrive','attio')"),
    )


class HttpSecret(WorkspaceOwned, Base):
    """A key for HTTP columns. Only its own website ever receives it."""

    __tablename__ = "http_secrets"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    host: Mapped[str]
    ciphertext: Mapped[bytes] = mapped_column(deferred=True)
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)

    @property
    def provider(self):  # Seals the name and website in with the key.
        return f"http:{self.name}:{self.host}"


class SlackDelivery(WorkspaceOwned, Base):
    __tablename__ = "slack_deliveries"
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    integration_id: Mapped[int]
    attempts: Mapped[int] = mapped_column(server_default="0")
    next_attempt: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "integration_id"],
            ["integrations.workspace_id", "integrations.id"],
            ondelete="CASCADE",
        ),
    )


class SharedRecipe(WorkspaceOwned, Base):
    __tablename__ = "shared_recipes"
    id: Mapped[int] = mapped_column(primary_key=True)
    template: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (UniqueConstraint("workspace_id", "id"),)


class ClientRecipe(WorkspaceOwned, Base):
    __tablename__ = "client_recipes"
    recipe_id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(primary_key=True)
    params: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        workspace_ref("recipe_id", "shared_recipes"),
        ForeignKeyConstraint(
            ["workspace_id", "client_id"], ["workspaces.parent_id", "workspaces.id"]
        ),
    )


class UsageCharge(WorkspaceOwned, Base):
    """Independent of table lifetime so deleting a table cannot reset the cap."""

    __tablename__ = "usage_charges"
    auto_table_id: Mapped[int | None]
    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    column_name: Mapped[str]
    provider: Mapped[str]
    job_id: Mapped[int | None]
    step: Mapped[str | None]
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    pending: Mapped[bool]
    __table_args__ = (
        Index("ix_usage_month", "workspace_id", "occurred_at"),
        UniqueConstraint("workspace_id", "job_id", "step"),
        CheckConstraint("amount >= 0"),
    )


class WriteRequest(WorkspaceOwned, Base):
    __tablename__ = "write_requests"
    key_id: Mapped[int] = mapped_column(
        ForeignKey("access_keys.id", ondelete="CASCADE"), primary_key=True
    )
    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    response: Mapped[bytes | None]


class Webhook(WorkspaceOwned, Base):
    __tablename__ = "webhooks"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str]
    events: Mapped[list] = mapped_column(JSONB)
    ciphertext: Mapped[bytes] = mapped_column(deferred=True)
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "url"),
    )


class WebhookDelivery(WorkspaceOwned, Base):
    __tablename__ = "webhook_deliveries"
    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint_id: Mapped[int]
    event_id: Mapped[int]
    attempts: Mapped[int] = mapped_column(server_default="0")
    next_attempt: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    status_code: Mapped[int | None]
    history: Mapped[list] = mapped_column(JSONB, server_default="[]")
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "endpoint_id"],
            ["webhooks.workspace_id", "webhooks.id"],
            ondelete="CASCADE",
        ),
        workspace_ref("event_id", "events"),
    )


class Schedule(WorkspaceOwned, Base):
    __tablename__ = "schedules"
    retry_count: Mapped[int] = mapped_column(server_default="0")
    table_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    settings: Mapped[dict] = mapped_column(JSONB)
    next_run: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
    )


class ProposalReceipt(WorkspaceOwned, Base):
    """A paid proposal has no job yet. Its receipt also pins the exact preview."""

    __tablename__ = "proposal_receipts"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    goal_hash: Mapped[str] = mapped_column(String(64))
    test_mode: Mapped[bool]
    provider: Mapped[str]
    model: Mapped[str]
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 8))
    status: Mapped[str]
    recipe: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ClientReport(WorkspaceOwned, Base):
    __tablename__ = "client_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accounts: Mapped[list] = mapped_column(JSONB)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
    )


class SheetLink(WorkspaceOwned, Base):
    """The one live link that serves a table's current rows to Google Sheets."""

    __tablename__ = "sheet_links"
    table_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
    )


class AccountNote(WorkspaceOwned, Base):
    __tablename__ = "account_notes"
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )
    domain: Mapped[str] = mapped_column(primary_key=True)
    text: Mapped[str]


class ShareInvite(WorkspaceOwned, Base):
    __tablename__ = "share_invites"
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AccountShare(WorkspaceOwned, Base):
    """Keep the consent record when the shared payload is withdrawn."""

    __tablename__ = "account_shares"
    id: Mapped[int] = mapped_column(primary_key=True)
    target_workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id"), index=True
    )
    table_id: Mapped[int | None]
    granted_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    accepted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accounts: Mapped[list] = mapped_column(JSONB)
    __table_args__ = (
        workspace_ref("table_id", "tables"),
        CheckConstraint("workspace_id <> target_workspace_id"),
        CheckConstraint("revoked_at IS NULL OR accounts = '[]'::jsonb"),
    )


class Mailbox(WorkspaceOwned, Base):
    __tablename__ = "mailboxes"
    provider: ClassVar[str] = "smtp"
    id: Mapped[int] = mapped_column(primary_key=True)
    host: Mapped[str]
    port: Mapped[int]
    username: Mapped[str]
    ciphertext: Mapped[bytes] = mapped_column(deferred=True)
    from_address: Mapped[str]
    from_name: Mapped[str]
    postal_address: Mapped[str]
    daily_limit: Mapped[int]
    imap_host: Mapped[str | None]
    # How people opt out of its emails: with a link, or by replying "stop".
    opt_out: Mapped[str] = mapped_column(server_default="link")
    next_send: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    error: Mapped[str | None]
    # When to look for replies again, and when that last worked.
    next_check: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "from_address", name="mailboxes_from_address_key"
        ),
        CheckConstraint("port IN (465, 587)"),
        CheckConstraint("daily_limit BETWEEN 1 AND 200"),
        CheckConstraint("opt_out = 'link' OR (opt_out = 'reply' AND imap_host IS NOT NULL)"),
    )


class Campaign(WorkspaceOwned, Base):
    """Emails approved together. `versions` holds the one or two texts as written."""

    __tablename__ = "campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    test_mode: Mapped[bool]
    versions: Mapped[list] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    __table_args__ = (Index("ix_campaigns_table", "workspace_id", "table_id", "id"),)


class Email(WorkspaceOwned, Base):
    """No foreign key to the table: deleting one must not reset the daily limit."""

    __tablename__ = "emails"
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    row_id: Mapped[int]
    message_hash: Mapped[str] = mapped_column(String(64))
    test_mode: Mapped[bool]
    address: Mapped[str]
    subject: Mapped[str]
    body: Mapped[str]
    unsubscribe_url: Mapped[str]  # Empty when people opt out by replying "stop".
    status: Mapped[str]
    reason: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Empty for a follow-up until the email before it is sent.
    next_attempt: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The id of the first email, on every email of a thread with follow-ups.
    thread_id: Mapped[int | None]
    step: Mapped[int] = mapped_column(server_default="0")
    wait_days: Mapped[int | None]
    message_id: Mapped[str | None]
    # The mailbox it goes out from. Limits follow the address, so connecting it again
    # does not reset them.
    from_address: Mapped[str]
    campaign_id: Mapped[int | None]
    version: Mapped[str | None]
    # What the person did, on the first email of a thread.
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bounced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unsubscribed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','sending','sent','unknown','failed','cancelled')"
        ),
        CheckConstraint("NOT test_mode OR status = 'sent'"),
        Index("ix_emails_table", "workspace_id", "table_id", "id"),
        Index(
            "ix_emails_campaign",
            "workspace_id",
            "campaign_id",
            postgresql_where=text("campaign_id IS NOT NULL"),
        ),
        Index("ix_emails_attempted", "workspace_id", "attempted_at"),
        Index(
            "ix_emails_thread",
            "workspace_id",
            "thread_id",
            "step",
            postgresql_where=text("thread_id IS NOT NULL"),
        ),
        Index(
            "ix_emails_pending",
            "workspace_id",
            "status",
            "next_attempt",
            postgresql_where=text("status IN ('queued','sending')"),
        ),
        Index(
            "ix_emails_once",
            "workspace_id",
            "table_id",
            "message_hash",
            "address",
            "test_mode",
            unique=True,
            postgresql_where=text("status NOT IN ('failed','cancelled')"),
        ),
    )


class OptOut(WorkspaceOwned, Base):
    __tablename__ = "email_opt_outs"
    id: Mapped[int] = mapped_column(primary_key=True)
    address: Mapped[str]
    source: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    __table_args__ = (
        UniqueConstraint("workspace_id", "address"),
        CheckConstraint("source IN ('unsubscribed','added')"),
    )


class IncomingReceipt(WorkspaceOwned, Base):
    __tablename__ = "incoming_receipts"
    table_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
    )


class TableVersion(WorkspaceOwned, Base):
    __tablename__ = "table_versions"
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    table_id: Mapped[int]
    reason: Mapped[str]
    actor: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    definition: Mapped[dict] = mapped_column(JSONB, deferred=True)
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        Index("ix_versions_table", "table_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "table_id"],
            ["tables.workspace_id", "tables.id"],
            ondelete="CASCADE",
        ),
    )


class VersionPart(WorkspaceOwned, Base):
    __tablename__ = "version_parts"
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE")
    )
    version_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    part: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    payload: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "version_id"],
            ["table_versions.workspace_id", "table_versions.id"],
            ondelete="CASCADE",
        ),
    )


class CompanyLogin(Base):
    """The company's own sign-in provider. It counts once the domain is proven.

    Signing in and switching workspace read other workspaces' rows, so this is not
    WorkspaceOwned. Every query names its workspace or a proven domain.
    """

    __tablename__ = "company_logins"
    provider: ClassVar[str] = "company-login"
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )
    domain: Mapped[str]
    proof: Mapped[str]
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issuer: Mapped[str]
    client_id: Mapped[str]
    ciphertext: Mapped[bytes] = mapped_column(deferred=True)
    endpoints: Mapped[dict] = mapped_column(JSONB)
    # When someone last signed in with these settings. Needed before `required`.
    worked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    required: Mapped[bool] = mapped_column(server_default="false")
    __table_args__ = (
        Index(
            "company_logins_domain",
            "domain",
            unique=True,
            postgresql_where=text("verified_at IS NOT NULL"),
        ),
        CheckConstraint(
            "NOT required OR (verified_at IS NOT NULL AND worked_at IS NOT NULL)",
            name="company_login_proven",
        ),
    )


class CompanyIdentity(Base):
    """Who a provider's `subject` is. An email address can pass to someone else."""

    __tablename__ = "company_identities"
    workspace_id: Mapped[int] = mapped_column(primary_key=True)
    issuer: Mapped[str] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int]
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("workspace_id", "issuer", "user_id"),
    )
