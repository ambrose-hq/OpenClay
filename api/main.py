from fastapi import Depends, FastAPI

from api.auth import authenticate
from api.auth import router as auth
from api.columns import router as columns
from api.csv_io import router
from api.grid import router as grid
from api.integrations import router as integrations
from api.keys import router as keys
from api.limits import limit_requests
from api.oauth import router as oauth
from api.partners import router as partners
from api.runs import router as runs
from api.scenarios import router as scenarios
from api.signin import router as signin
from api.tables import router as tables

app = FastAPI(title="OpenClay")
app.middleware("http")(limit_requests)
app.include_router(auth)
app.include_router(signin)
app.include_router(oauth)
for resource in (
    router,
    tables,
    grid,
    columns,
    keys,
    scenarios,
    runs,
    integrations,
    partners,
):
    app.include_router(resource, dependencies=[Depends(authenticate)])


@app.get("/health")
def health():
    return {"status": "ok"}
