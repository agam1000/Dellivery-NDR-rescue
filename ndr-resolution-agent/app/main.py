from fastapi import FastAPI
from app.api.routes.evals import router
app = FastAPI()

app.include_router(router, prefix="/api/eval")

@app.get("/health")
def health():
    return {"status": "ok"}
