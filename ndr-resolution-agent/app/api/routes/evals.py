from fastapi import APIRouter
from pydantic import BaseModel
router = APIRouter()
class ConversationRequest(BaseModel):
    awb : str
    tms_api_key : str


@router.post("/conversations")
def start_conversation(request:ConversationRequest):
    return {
    "status": "ok",
    "awb": request.awb
}
