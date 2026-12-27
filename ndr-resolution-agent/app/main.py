import logging
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from app.api.routes.brands import router as brands_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.evals import router as evals_router
from app.api.routes.ndr import router as ndr_router
from app.api.routes.webhooks import router as webhooks_router

logger = logging.getLogger(__name__)

app = FastAPI(
    title="NDR Resolution Agent API",
    version="1.0.0",
    description="AI-powered NDR Resolution Agent with safe TMS execution, brand policies, and ops dashboard.",
)

app.include_router(evals_router, prefix="/api/eval", tags=["eval"])
app.include_router(webhooks_router, prefix="/api/webhooks", tags=["webhooks"])
app.include_router(ndr_router, prefix="/api", tags=["ndr"])
app.include_router(brands_router, prefix="/api/brands", tags=["brands"])
app.include_router(dashboard_router, tags=["dashboard"])


@app.exception_handler(Exception)
async def safe_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


@app.get("/health", tags=["health"])
def health():
    return {"status": "ok"}
