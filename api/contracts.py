"""Response types shared across the original and versioned routes."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class Named(BaseModel):
    id: int
    name: str


class WorkspaceInfo(Named):
    role: str


class ClientInfo(Named):
    monthly_cap: str


class NewClientInfo(ClientInfo):
    token: str


class AccessKeyInfo(Named):
    masked: str


class IssuedKey(AccessKeyInfo):
    token: str


class ProviderInfo(BaseModel):
    id: int
    masked: str
    provider: str
    missing_prices: list[str]


class DestinationInfo(BaseModel):
    provider: str
    masked: str
    events: list[str]


class TableCreated(BaseModel):
    table_id: int


class ImportReport(TableCreated):
    inserted: int
    duplicate_lines: list[int]
    invalid_rows: list[dict]


class ColumnInfo(Named):
    spec: dict
    params: dict
    version: str


class ColumnSettings(Named):
    run_if: str | None = None
    kind: str
    hidden: bool
    segments: list[str]
    source: str | None
    # Every field and column it works from, in any segment. Not those of `run_if`.
    reads: list[str]
    definition: dict | None


class RunInfo(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: int
    status: str
    budget: str
    cell_budget: str | None
    done: int | None = None
    failed: int | None = None
    total: int | None = None
    skipped: int | None = None
    unsupported: int | None = None
    # How many answers failed for each reason. The codes are in shared/reasons.py.
    failures: dict[str, int] = {}
    spent: str


class GridRow(BaseModel):
    account_note: str | None = None
    domain: str | None = None
    id: int
    inputs: dict
    outdated: list[int] = []
    tags: list[str]
    values: dict
    weak: list[int] = []


class Grid(BaseModel):
    sample_researched_on: str | None = None
    name: str
    fields: list[str]
    key_field: str
    columns: list[dict]
    rows: list[GridRow]
    run: RunInfo | None
    scenarios: list[dict]


class Observation(BaseModel):
    change: dict | None
    id: int
    current: bool
    rule: str
    value: object
    date: datetime
    scenario: int | None
    mode: str
    model: str | None
    cost: str
    evidence: list[dict]


class LastTry(BaseModel):
    run_id: int
    status: str
    reason: str | None


class UsageLine(BaseModel):
    column: str
    provider: str
    calls: int
    spent: str
    reserved: str


class UsageReport(BaseModel):
    month: str
    spent: str
    reserved: str
    items: list[UsageLine]


class ScenarioReport(Named):
    table_id: int
    status: str
    column: str
    spec: dict
    params: dict
    summary: dict
    rows: list[dict]


class DeliveryInfo(BaseModel):
    id: int
    event_id: int
    attempts: int
    status_code: int | None
    history: list[dict]
    next_attempt: datetime | None
