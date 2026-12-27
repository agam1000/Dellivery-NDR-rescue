import json
from typing import Optional

from app.models.message import MessageStatus
from app.service.conversation_engine import ConversationEngine
from app.service.messaging_adapter import (
    InboundWebhookMessage,
    MessagingAdapter,
    StatusWebhookEvent,
)


class WebhookSignatureError(Exception):
    """Raised when an incoming webhook fails signature verification."""


class WebhookProcessor:
    """Processes inbound messaging webhooks and delivery status callbacks idempotently."""

    def __init__(
        self,
        adapter: MessagingAdapter,
        engine: ConversationEngine,
        require_signature: bool = True,
    ):
        self.adapter = adapter
        self.engine = engine
        self.require_signature = require_signature

    def process_raw(
        self,
        raw_body: bytes,
        signature: Optional[str] = None,
    ) -> dict:
        if self.require_signature:
            if not signature or not self.adapter.verify_webhook_signature(
                raw_body, signature
            ):
                raise WebhookSignatureError("Invalid webhook signature")

        payload = json.loads(raw_body.decode("utf-8"))
        return self.process_payload(payload)

    def process_payload(self, payload: dict) -> dict:
        events = self.adapter.parse_webhook(payload)
        results = []

        for event in events:
            event_type = (
                "inbound_message"
                if isinstance(event, InboundWebhookMessage)
                else "status_update"
            )
            is_new = self.engine.store.record_webhook_event(
                event.event_id, event_type
            )
            if not is_new:
                results.append(
                    {"event_id": event.event_id, "status": "duplicate"}
                )
                continue

            if isinstance(event, InboundWebhookMessage):
                results.append(self._handle_inbound(event))
            elif isinstance(event, StatusWebhookEvent):
                results.append(self._handle_status(event))

        return {"processed": len(results), "results": results}

    def _handle_inbound(self, event: InboundWebhookMessage) -> dict:
        ndr_id = event.ndr_id
        if not ndr_id:
            if not hasattr(self.engine.opt_out_service, "get_customer_id"):
                return {
                    "event_id": event.event_id,
                    "status": "ignored",
                    "reason": "no_ndr_id_and_no_customer_lookup",
                }
            try:
                customer_id = self.engine.opt_out_service.get_customer_id(
                    event.phone
                )
            except ValueError:
                return {
                    "event_id": event.event_id,
                    "status": "ignored",
                    "reason": "invalid_phone",
                }
            active = self.engine.store.get_active_by_customer_id(customer_id)
            if active is None:
                return {
                    "event_id": event.event_id,
                    "status": "ignored",
                    "reason": "no_active_conversation",
                }
            ndr_id = active.ndr_id

        outcome = self.engine.process_customer_response(
            ndr_id,
            event.phone,
            event.content,
        )
        return {
            "event_id": event.event_id,
            "status": outcome["status"],
            "ndr_id": ndr_id,
        }

    def _handle_status(self, event: StatusWebhookEvent) -> dict:
        updated = self.engine.store.update_message_status_by_provider_id(
            event.provider_message_id,
            MessageStatus(event.status),
        )
        if updated is None:
            return {
                "event_id": event.event_id,
                "status": "ignored",
                "reason": "unknown_provider_message_id",
            }
        return {
            "event_id": event.event_id,
            "status": "updated",
            "message_id": updated.message_id,
            "message_status": updated.status.value,
        }
