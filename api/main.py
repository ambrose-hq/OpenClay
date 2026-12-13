from fastapi import FastAPI

app = FastAPI(title="OpenClay")


@app.get("/health")
def health():
    return {"status": "ok"}
