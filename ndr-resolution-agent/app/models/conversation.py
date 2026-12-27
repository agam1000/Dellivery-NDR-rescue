
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
import uuid


class ConversationStatus(str, Enum):
    INITIATED = "INITIATED"
    WAITING_FOR_CUSTOMER = "WAITING_FOR_CUSTOMER"
    COLLECTING_INFORMATION = "COLLECTING_INFORMATION"
    READY_FOR_VALIDATION = "READY_FOR_VALIDATION"
    COMPLETED = "COMPLETED"
    SUPPRESSED = "SUPPRESSED"
    CLOSED = "CLOSED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


VALID_TRANSITIONS = {
    ConversationStatus.INITIATED: {
        ConversationStatus.WAITING_FOR_CUSTOMER,
        ConversationStatus.COLLECTING_INFORMATION,
        ConversationStatus.SUPPRESSED,
        ConversationStatus.CLOSED,
        ConversationStatus.NEEDS_REVIEW,
    },
    ConversationStatus.WAITING_FOR_CUSTOMER: {
        ConversationStatus.COLLECTING_INFORMATION,
        ConversationStatus.READY_FOR_VALIDATION,
        ConversationStatus.SUPPRESSED,
        ConversationStatus.CLOSED,
        ConversationStatus.NEEDS_REVIEW,
    },
    ConversationStatus.COLLECTING_INFORMATION: {
        ConversationStatus.WAITING_FOR_CUSTOMER,
        ConversationStatus.READY_FOR_VALIDATION,
        ConversationStatus.SUPPRESSED,
        ConversationStatus.CLOSED,
        ConversationStatus.NEEDS_REVIEW,
    },
    ConversationStatus.READY_FOR_VALIDATION: {
        ConversationStatus.COMPLETED,
        ConversationStatus.NEEDS_REVIEW,
        ConversationStatus.CLOSED,
        ConversationStatus.SUPPRESSED,
    },
    ConversationStatus.NEEDS_REVIEW: {
        ConversationStatus.WAITING_FOR_CUSTOMER,
        ConversationStatus.READY_FOR_VALIDATION,
        ConversationStatus.COMPLETED,
        ConversationStatus.CLOSED,
        ConversationStatus.SUPPRESSED,
    },
    ConversationStatus.COMPLETED: set(),
    ConversationStatus.SUPPRESSED: set(),
    ConversationStatus.CLOSED: set(),
}


def validate_transition(
    from_status: ConversationStatus,
    to_status: ConversationStatus,
) -> None:
    """Validate that a conversation status transition is permitted."""
    if from_status == to_status:
        return
    allowed = VALID_TRANSITIONS.get(from_status, set())
    if to_status not in allowed:
        raise ValueError(
            f"Invalid conversation status transition: {from_status.value} -> {to_status.value}"
        )


@dataclass
class Conversation:
    awb: str
    ndr_id: str
    reason_code: str
    normalized_reason: str
    language: str = "en"
    status: ConversationStatus = ConversationStatus.INITIATED
    collected_data: dict = field(default_factory=dict)
    customer_id: Optional[str] = None
    reminder_count: int = 0
    invalid_attempt_count: int = 0
    escalation_reason: Optional[str] = None
    conversation_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
