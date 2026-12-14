from fastapi import FastAPI

from api.csv_io import router
from api.keys import router as keys

app = FastAPI(title="OpenClay")
app.include_router(router)
app.include_router(keys)


@app.get("/health")
def health():
    return {"status": "ok"}
