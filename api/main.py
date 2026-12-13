from fastapi import FastAPI

from api.csv_io import router

app = FastAPI(title="OpenClay")
app.include_router(router)


@app.get("/health")
def health():
    return {"status": "ok"}
