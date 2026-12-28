from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from api.ai_columns import router as ai_columns
from api.ask import router as ask
from api.auth import authenticate
from api.auth import router as auth
from api.blame import router as blame
from api.builder import router as builder
from api.calculated_columns import router as calculated_columns
from api.clay import router as clay
from api.column_groups import router as column_groups
from api.column_layout import router as column_layout
from api.columns import router as columns
from api.companies import router as companies
from api.company_login import router as company_login
from api.company_search import router as company_search
from api.corrections import router as corrections
from api.crm_import import router as crm_import
from api.csv_io import router
from api.customers import public as invite_requests
from api.customers import router as customers
from api.emails import mailbox, unsubscribe
from api.emails import router as emails
from api.errors import http_error, invalid
from api.grid import router as grid
from api.http_columns import keys as http_keys
from api.http_columns import router as http_columns
from api.incoming import public as receive_rows
from api.incoming import router as incoming
from api.integrations import router as integrations
from api.keys import router as keys
from api.limits import limit_requests
from api.linked_tables import router as linked_tables
from api.notes import router as notes
from api.oauth import router as oauth
from api.partners import router as partners
from api.recipe_files import router as recipe_files
from api.reports import public as public_reports
from api.reports import router as reports
from api.requests import Replay, replay_response, replay_writes
from api.rows import router as rows
from api.runs import router as runs
from api.sample import router as sample
from api.scenarios import router as scenarios
from api.schedule import router as schedule
from api.shares import router as shares
from api.sheets import public as public_sheets
from api.sheets import router as sheets
from api.signin import router as signin
from api.similar import router as similar
from api.spec import publish
from api.table_copies import router as copies
from api.tables import router as tables
from api.team import router as team
from api.templates import router as templates
from api.views import router as views
from api.webhooks import router as webhooks

app = FastAPI(
    title="Open Prospect",
    version="1.0.0",
    description="Use a workspace bearer key for /v1. List reads accept limit (default 100, maximum 500) and offset. Errors include code and message.",
)
app.middleware("http")(limit_requests)
app.middleware("http")(replay_writes)
app.add_exception_handler(Replay, replay_response)
app.add_exception_handler(HTTPException, http_error)
app.add_exception_handler(RequestValidationError, invalid)
app.include_router(receive_rows)
app.include_router(public_reports)
app.include_router(public_sheets)
app.include_router(unsubscribe)
app.include_router(auth)
app.include_router(signin)
app.include_router(company_login)
app.include_router(invite_requests)
app.include_router(oauth)
for resource in (router, tables, grid, columns, keys, scenarios, runs):
    app.include_router(
        resource, dependencies=[Depends(authenticate)], include_in_schema=False
    )
    app.include_router(resource, prefix="/v1", dependencies=[Depends(authenticate)])
for resource in (
    ask,
    sample,
    copies,
    linked_tables,
    column_groups,
    column_layout,
    ai_columns,
    calculated_columns,
    http_columns,
    http_keys,
    companies,
    rows,
    views,
    corrections,
    crm_import,
    team,
    customers,
    similar,
    reports,
    notes,
    shares,
    sheets,
    incoming,
    integrations,
    partners,
    webhooks,
    blame,
    company_search,
    schedule,
    recipe_files,
    templates,
    builder,
    clay,
    mailbox,
    emails,
):
    app.include_router(resource, dependencies=[Depends(authenticate)])


@app.get("/health")
def health():
    return {"status": "ok"}


publish(app)
