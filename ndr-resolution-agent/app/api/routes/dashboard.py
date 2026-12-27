from pathlib import Path
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

_TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "templates" / "dashboard.html"


@router.get("/dashboard", response_class=HTMLResponse)
def operations_dashboard():
    return HTMLResponse(content=_TEMPLATE_PATH.read_text(encoding="utf-8"))
