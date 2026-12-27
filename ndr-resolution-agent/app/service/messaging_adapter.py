from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import hashlib
import hmac
import os
import uuid
from typing import List, Optional, Union
import httpx


class MessagingProviderError(Exception):
    """Raised when a messaging provider call fails."""

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class MessagingConfigurationError(Exception):
    """Raised when required provider credentials are missing."""


@dataclass
class SendResult:
    success: bool
    provider_message_id: Optional[str] = None
    error: Optional[str] = None
    retryable: bool = False


@dataclass
class InboundWebhookMessage:
    event_id: str
    phone: str
    content: str
    ndr_id: Optional[str] = None
    provider_message_id: Optional[str] = None


@dataclass
class StatusWebhookEvent:
    event_id: str
    provider_message_id: str
    status: str  # "SENT" | "DELIVERED" | "FAILED"
    error: Optional[str] = None


WebhookEvent = Union[InboundWebhookMessage, StatusWebhookEvent]


class MessagingAdapter(ABC):
    """Provider-independent messaging adapter interface."""

    @abstractmethod
    def send_message(
        self,
        phone: str,
        content: str,
        metadata: Optional[dict] = None,
    ) -> SendResult:
        """Send an outbound text message to the customer."""

    @abstractmethod
    def verify_webhook_signature(self, payload: bytes, signature: str) -> bool:
        """Verify HMAC signature on an incoming webhook request."""

    @abstractmethod
    def parse_webhook(self, payload: dict) -> List[WebhookEvent]:
        """Parse provider webhook payload into normalized events."""


def verify_hmac_sha256_signature(
    secret: str,
    payload: bytes,
    signature: str,
) -> bool:
    """Verify a `sha256=<hex>` signature header using constant-time comparison."""
    if not secret or not signature:
        return False
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


class MockMessagingAdapter(MessagingAdapter):
    """In-memory mock messaging adapter for local testing and evaluation."""

    def __init__(self, webhook_secret: str = "mock-webhook-secret"):
        self.webhook_secret = webhook_secret
        self.sent_messages: List[dict] = []
        self._failures_remaining = 0
        self._failure_retryable = True
        self._fail_always = False

    def simulate_failures(
        self,
        count: int = 1,
        retryable: bool = True,
        always: bool = False,
    ) -> None:
        self._failures_remaining = count
        self._failure_retryable = retryable
        self._fail_always = always

    def send_message(
        self,
        phone: str,
        content: str,
        metadata: Optional[dict] = None,
    ) -> SendResult:
        if self._fail_always or self._failures_remaining > 0:
            if self._failures_remaining > 0:
                self._failures_remaining -= 1
            return SendResult(
                success=False,
                error="Simulated provider error",
                retryable=self._failure_retryable,
            )

        msg_id = f"mock_{uuid.uuid4().hex[:16]}"
        self.sent_messages.append(
            {
                "provider_message_id": msg_id,
                "phone": phone,
                "content": content,
                "metadata": metadata or {},
            }
        )
        return SendResult(success=True, provider_message_id=msg_id)

    def verify_webhook_signature(self, payload: bytes, signature: str) -> bool:
        return verify_hmac_sha256_signature(self.webhook_secret, payload, signature)

    def parse_webhook(self, payload: dict) -> List[WebhookEvent]:
        events: List[WebhookEvent] = []
        for item in payload.get("events", []):
            event_type = item.get("type")
            if event_type == "message":
                events.append(
                    InboundWebhookMessage(
                        event_id=item["event_id"],
                        phone=item["from"],
                        content=item["text"],
                        ndr_id=item.get("ndr_id"),
                        provider_message_id=item.get("provider_message_id"),
                    )
                )
            elif event_type == "status":
                events.append(
                    StatusWebhookEvent(
                        event_id=item["event_id"],
                        provider_message_id=item["provider_message_id"],
                        status=item["status"].upper(),
                        error=item.get("error"),
                    )
                )
        return events


class WhatsAppBusinessAdapter(MessagingAdapter):
    """Meta WhatsApp Cloud API adapter (requires WHATSAPP_* env credentials)."""

    STATUS_MAP = {
        "sent": "SENT",
        "delivered": "DELIVERED",
        "read": "DELIVERED",
        "failed": "FAILED",
    }

    def __init__(
        self,
        access_token: Optional[str] = None,
        phone_number_id: Optional[str] = None,
        app_secret: Optional[str] = None,
        api_version: str = "v19.0",
        http_client: Optional[httpx.Client] = None,
    ):
        self.access_token = access_token or os.getenv("WHATSAPP_ACCESS_TOKEN")
        self.phone_number_id = phone_number_id or os.getenv("WHATSAPP_PHONE_NUMBER_ID")
        self.app_secret = app_secret or os.getenv("WHATSAPP_APP_SECRET", "")
        self.api_version = api_version
        self._client = http_client

    def _get_client(self) -> httpx.Client:
        if self._client is not None:
            return self._client
        return httpx.Client(timeout=10.0)

    def send_message(
        self,
        phone: str,
        content: str,
        metadata: Optional[dict] = None,
    ) -> SendResult:
        if not self.access_token or not self.phone_number_id:
            raise MessagingConfigurationError(
                "WhatsApp credentials (WHATSAPP_ACCESS_TOKEN, WHATSAPP_PHONE_NUMBER_ID) are not configured"
            )

        url = f"https://graph.facebook.com/{self.api_version}/{self.phone_number_id}/messages"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }
        body = {
            "messaging_product": "whatsapp",
            "to": phone.lstrip("+"),
            "type": "text",
            "text": {"body": content},
        }

        try:
            client = self._get_client()
            response = client.post(url, headers=headers, json=body)
            if response.status_code in (429, 500, 502, 503, 504):
                return SendResult(
                    success=False,
                    error=f"HTTP {response.status_code}",
                    retryable=True,
                )
            if response.status_code >= 400:
                return SendResult(
                    success=False,
                    error=f"HTTP {response.status_code}",
                    retryable=False,
                )
            data = response.json()
            messages = data.get("messages") or []
            provider_id = messages[0].get("id") if messages else None
            return SendResult(success=True, provider_message_id=provider_id)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            return SendResult(success=False, error=str(exc), retryable=True)

    def verify_webhook_signature(self, payload: bytes, signature: str) -> bool:
        return verify_hmac_sha256_signature(self.app_secret, payload, signature)

    def parse_webhook(self, payload: dict) -> List[WebhookEvent]:
        events: List[WebhookEvent] = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []):
                    if msg.get("type") == "text":
                        msg_id = msg.get("id", "")
                        events.append(
                            InboundWebhookMessage(
                                event_id=f"wa_msg_{msg_id}",
                                phone=msg.get("from", ""),
                                content=msg.get("text", {}).get("body", ""),
                                provider_message_id=msg_id,
                            )
                        )
                for st in value.get("statuses", []):
                    wa_status = (st.get("status") or "").lower()
                    mapped = self.STATUS_MAP.get(wa_status)
                    if mapped:
                        msg_id = st.get("id", "")
                        events.append(
                            StatusWebhookEvent(
                                event_id=f"wa_status_{msg_id}_{mapped}",
                                provider_message_id=msg_id,
                                status=mapped,
                            )
                        )
        return events
