"""Preview one Apollo page before creating or extending a company table."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.dialects.postgresql import insert

from api.columns import Database, editable
from api.limits import one_of_few
from api.runs import Money
from api.scenarios import PreviewMeter
from api.versions import LARGE_IMPORT, snapshot
from shared.domains import normalize_domain
from shared.hashing import content_hash
from shared.models import Row, Table
from shared.provider_runtime import ProviderError
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1/company-search")
Text = Annotated[str, Field(min_length=1, max_length=150)]
FIELDS = ["domain", "name", "industry", "location", "employees", "funding"]


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    industry: Text | None = None
    location: Text | None = None
    employees_min: int | None = Field(None, ge=1)
    employees_max: int | None = Field(None, ge=1)
    funding_min: int | None = Field(None, ge=0)
    funding_max: int | None = Field(None, ge=0)
    page: int = Field(1, ge=1, le=500)
    limit: int = Field(25, ge=1, le=100)

    @model_validator(mode="after")
    def ranges(self):
        for low, high in [
            (self.employees_min, self.employees_max),
            (self.funding_min, self.funding_max),
        ]:
            if low is not None and high is not None and low > high:
                raise ValueError("Invalid search range")
        if not self.model_dump(exclude_none=True, exclude={"limit", "page"}):
            raise ValueError("Choose at least one filter")
        return self

    def filters(self):
        payload = {"page": self.page, "per_page": self.limit}
        if self.industry:
            payload["organization_industries"] = [self.industry]
        if self.location:
            payload["organization_locations"] = [self.location]
        if self.employees_min or self.employees_max:
            payload["organization_num_employees_ranges"] = [
                f"{self.employees_min or 1},{self.employees_max or 100000000}"
            ]
        funding = {
            k: v
            for k, v in [("min", self.funding_min), ("max", self.funding_max)]
            if v is not None
        }
        if funding:
            payload["total_funding_range"] = funding
        return payload


class BuildList(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    search: Search
    preview_id: str
    budget: Money
    name: Text = "Company search"
    table_id: int | None = None


class Estimate(BaseModel):
    max_cost: str
    max_rows: int
    preview_id: str
    test_mode: bool


class SearchResult(BaseModel):
    table_id: int
    inserted: int
    skipped: int
    cost: str


def estimate(db, body, meter):
    try:
        price = meter.price("apollo.search")
    except ProviderError as exc:
        raise HTTPException(422, str(exc)) from None
    token = content_hash(
        [workspace_id(db), body.filters(), meter.test_mode, str(price)]
    )
    return Estimate(
        max_cost=str(price),
        max_rows=body.limit,
        preview_id=token,
        test_mode=meter.test_mode,
    )


@router.post("/preview", response_model=Estimate)
def preview_company_search(body: Search, db: Database):
    """Estimate the maximum cost of one filtered page without dispatching a search."""
    return estimate(db, body, PreviewMeter(db, 0))


@router.post(
    "", status_code=201, response_model=SearchResult, dependencies=[Depends(one_of_few)]
)
def build_company_list(body: BuildList, db: Database):
    """Use a matching cost preview and budget to create a company table or append unique domains."""
    if body.table_id is not None:
        table = editable(db, body.table_id)
        if table.row_key_field != "domain" or table.key_type != "domain":
            raise HTTPException(422, "Choose a table keyed by company domain")
    else:
        table = Table(
            name=body.name,
            row_key_field="domain",
            key_type="domain",
            input_fields=FIELDS,
        )
    meter = PreviewMeter(db, body.budget)
    meter.column_name = "company_search"
    meter.provider = "apollo"
    if body.preview_id != estimate(db, body.search, meter).preview_id:
        raise HTTPException(409, "Preview the current search and price first")
    result = meter.call(
        "apollo.search",
        meter.price("apollo.search"),
        lambda s: meter.providers(s).companies(body.search.filters()),
    )
    companies = result.data["companies"][: body.search.limit]
    db.add(table)
    db.flush()
    records = {}
    for company in companies:
        try:
            domain = normalize_domain(str(company.get("domain") or ""))
        except ValueError:
            continue
        fields = {
            key: str(company.get(key) if company.get(key) is not None else "").replace(
                "\x00", ""
            )
            for key in table.input_fields
        }
        fields["domain"] = domain
        records.setdefault(
            domain,
            {
                "workspace_id": workspace_id(db),
                "table_id": table.id,
                "row_key": domain,
                "inputs": fields,
            },
        )
    added = 0
    if body.table_id is not None and len(records) >= LARGE_IMPORT:
        snapshot(db, table.id, f"Imported {len(records)} companies")
    if records:
        stmt = (
            insert(Row)
            .on_conflict_do_nothing(index_elements=[Row.table_id, Row.row_key])
            .returning(Row.id)
        )
        added = len(db.scalars(stmt, list(records.values())).all())
    report = SearchResult(
        table_id=table.id,
        inserted=added,
        skipped=len(companies) - added,
        cost=str(meter.cost),
    )
    db.commit()
    return report
