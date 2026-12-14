from fastapi import FastAPI

from api.columns import router as columns
from api.csv_io import router
from api.grid import router as grid
from api.keys import router as keys
from api.runs import router as runs
from api.scenarios import router as scenarios
from api.tables import router as tables

app = FastAPI(title="OpenClay")
app.include_router(router)
app.include_router(tables)
app.include_router(grid)
app.include_router(columns)
app.include_router(keys)
app.include_router(scenarios)
app.include_router(runs)


@app.get("/health")
def health():
    return {"status": "ok"}
