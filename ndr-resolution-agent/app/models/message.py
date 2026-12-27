from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
import uuid


class MessageDirection(str, Enum):
    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class MessageStatus(str, Enum):
    PENDING = "PENDING"
    SENT = "SENT"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    RECEIVED = "RECEIVED"


VALID_MESSAGE_TRANSITIONS = {
    MessageStatus.PENDING: {MessageStatus.SENT, MessageStatus.FAILED},
    MessageStatus.SENT: {MessageStatus.DELIVERED, MessageStatus.FAILED},
    MessageStatus.DELIVERED: set(),
    MessageStatus.FAILED: set(),
    MessageStatus.RECEIVED: set(),
}


def validate_message_transition(
    from_status: MessageStatus,
    to_status: MessageStatus,
) -> None:
    """Validate outbound/inbound message status transitions."""
    if from_status == to_status:
        return
    allowed = VALID_MESSAGE_TRANSITIONS.get(from_status, set())
    if to_status not in allowed:
        raise ValueError(
            f"Invalid message status transition: {from_status.value} -> {to_status.value}"
        )


@dataclass
class Message:
    conversation_id: str
    direction: MessageDirection
    content: str
    status: MessageStatus
    provider_message_id: Optional[str] = None
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
