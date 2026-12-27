import os
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response

from app.service.conversation_engine import ConversationEngine
from app.service.messaging_adapter import MockMessagingAdapter, WhatsAppBusinessAdapter
from app.service.webhook_processor import WebhookProcessor, WebhookSignatureError

router = APIRouter()

_default_processor: Optional[WebhookProcessor] = None


def get_webhook_processor() -> WebhookProcessor:
    global _default_processor
    if _default_processor is None:
        provider = os.getenv("MESSAGING_PROVIDER", "mock").lower()
        if provider == "whatsapp":
            adapter = WhatsAppBusinessAdapter()
        else:
            adapter = MockMessagingAdapter(
                webhook_secret=os.getenv("MESSAGING_WEBHOOK_SECRET", "mock-webhook-secret")
            )
        engine = ConversationEngine()
        _default_processor = WebhookProcessor(
            adapter=adapter,
            engine=engine,
            require_signature=os.getenv("WEBHOOK_REQUIRE_SIGNATURE", "true").lower() == "true",
        )
    return _default_processor


def set_webhook_processor(processor: Optional[WebhookProcessor]) -> None:
    """Override the active WebhookProcessor (primarily for tests and app wiring)."""
    global _default_processor
    _default_processor = processor


@router.get("/messaging")
def verify_webhook(
    hub_mode: Optional[str] = Query(None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(None, alias="hub.challenge"),
):
    expected_token = os.getenv("WHATSAPP_VERIFY_TOKEN")
    if (
        hub_mode == "subscribe"
        and expected_token
        and hub_verify_token == expected_token
        and hub_challenge is not None
    ):
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@router.post("/messaging")
async def receive_messaging_webhook(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(None, alias="X-Hub-Signature-256"),
):
    raw_body = await request.body()
    processor = get_webhook_processor()
    try:
        return processor.process_raw(raw_body, signature=x_hub_signature_256)
    except WebhookSignatureError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
