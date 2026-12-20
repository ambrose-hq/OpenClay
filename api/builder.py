"""Turn a goal into inspectable column definitions before creating a table."""

import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from api.auth import Database
from api.recipe_files import Recipe, install
from shared.domains import normalize_domain
from shared.hashing import content_hash
from shared.models import Row, Table
from shared.sandbox import enabled
from shared.workspaces import workspace_id

router = APIRouter(prefix="/v1/builder")


class Goal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    goal: str = Field(min_length=3, max_length=800, pattern=r"^[^\x00]+$")


class Create(Goal):
    preview_id: str
    name: str = Field("Prospects", min_length=1, max_length=150, pattern=r"^[^\x00]+$")
    domains: list[str] = Field(default_factory=list, max_length=2000)


class Proposal(BaseModel):
    preview_id: str
    input_fields: list[str]
    columns: list[dict]
    test_mode: bool


def size_rule(text):
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    units = r"\s*(?:employees?|staff|people|workers?|team members?)\b"
    if match := re.search(r"(\d{1,9})\s*(?:-|–|to|and)\s*(\d{1,9})" + units, text):
        low, high = map(int, match.groups())
        if low > high:
            raise HTTPException(422, "Check the employee range")
        return "minimum <= employees <= maximum", {"minimum": low, "maximum": high}
    if match := re.search(
        r"\b(at least|over|more than|under|fewer than|less than|at most|up to)\s+(\d{1,9})"
        + units,
        text,
    ):
        op = {
            "at least": ">=",
            "over": ">",
            "more than": ">",
            "under": "<",
            "fewer than": "<",
            "less than": "<",
            "at most": "<=",
            "up to": "<=",
        }[match[1]]
        key = "minimum" if op.startswith(">") else "maximum"
        return f"employees {op} {key}", {key: int(match[2])}
    if match := re.search(r"(\d{1,9})\+" + units, text):
        return "employees >= minimum", {"minimum": int(match[1])}
    return None


def definitions(goal):
    text = goal.lower()
    result = []
    criteria = []
    params = {}

    def research(name, prompt, **options):
        result.append(
            {"name": name, "input_field": "domain", "prompt": prompt, **options}
        )

    rule = size_rule(text)
    if rule or re.search(r"\b(employees?|headcount|company size|staff)\b", text):
        research("employees", "Employee count", waterfall=["apollo", "hunter", "pdl"])
        if rule:
            expression, params = rule
            criteria.append(expression)
    if re.search(r"\b(funded|funding|raised|investment)\b", text):
        research("funding", "Total funding raised in USD", waterfall=["apollo", "pdl"])
    if re.search(
        r"\b(industry|sector|software|fintech|saas|healthcare|manufacturing)\b", text
    ):
        research("industry", "Industry", waterfall=["hunter", "apollo"])
    if re.search(r"\b(headquarters|location|located|based in|country)\b", text):
        research("location", "Headquarters location", waterfall=["apollo", "hunter"])
    if re.search(r"\b(hiring|recruiting|job openings|vacancies)\b", text):
        research(
            "hiring",
            "Is the company currently hiring for the roles described in this goal? "
            + goal,
            source="web",
            value_type="bool",
            checker=True,
        )
        criteria.append("hiring")
    role = re.search(
        r"\b(?:CEO|CTO|CFO|CMO|COO|founder|co-founder|(?:head|director|vp|vice president) of (?:business development|customer success|product|finance|sales|marketing|engineering|operations|people|recruiting|growth|design))\b",
        goal,
        re.IGNORECASE,
    )
    if role:
        result.append({"name": "contacts", "input_field": "domain", "role": role[0]})
    if not result:
        research("answer", goal, source="web", checker=True)
    if criteria:
        result.append(
            {"name": "fit", "formula": " and ".join(criteria), "params": params}
        )
    return Recipe(version=1, columns=[{"definition": d} for d in result])


def propose(db, goal):
    recipe = definitions(goal)
    mode = enabled(db)
    columns = []
    for entry in recipe.columns:
        definition = entry.definition.model_dump(exclude_none=True)
        if "waterfall" in definition:
            definition["source"] = definition["waterfall"][0]
        if (
            definition.get("source") != "web"
            and not definition.get("checker")
            and not definition.get("depends_on")
        ):
            definition.pop("provider", None)
            definition.pop("model", None)
        columns.append(definition)
    fingerprint = content_hash([workspace_id(db), mode, goal, recipe.model_dump()])
    return recipe, Proposal(
        preview_id=fingerprint, input_fields=["domain"], columns=columns, test_mode=mode
    )


@router.post("/preview", response_model=Proposal)
def preview_goal(body: Goal, db: Database):
    """Propose columns locally for a plain-English goal without writing data or calling providers."""
    return propose(db, body.goal)[1]


@router.post("", status_code=201)
def create_from_goal(body: Create, db: Database) -> dict:
    """Create the previewed domain table and optional seed rows without running any columns."""
    recipe, proposal = propose(db, body.goal)
    if proposal.preview_id != body.preview_id:
        raise HTTPException(
            409, "Preview this goal in the current workspace and provider mode"
        )
    try:
        domains = dict.fromkeys(map(normalize_domain, body.domains))
    except ValueError:
        raise HTTPException(422, "Supply valid company domains") from None
    table = Table(
        name=body.name,
        row_key_field="domain",
        key_type="domain",
        input_fields=proposal.input_fields,
    )
    db.add(table)
    db.flush()
    columns = install(db, table, recipe)
    db.add_all(Row(table_id=table.id, row_key=d, inputs={"domain": d}) for d in domains)
    result = {"table_id": table.id, "inserted": len(domains), "columns": columns}
    db.commit()
    return result
