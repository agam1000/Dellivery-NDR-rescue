from fastapi import FastAPI
from app.api.routes.evals import router as evals_router
from app.api.routes.webhooks import router as webhooks_router

app = FastAPI(title="NDR Resolution Agent API")

app.include_router(evals_router, prefix="/api/eval", tags=["eval"])
app.include_router(webhooks_router, prefix="/api/webhooks", tags=["webhooks"])

@app.get("/health")
def health():
    return {"status": "ok"}
