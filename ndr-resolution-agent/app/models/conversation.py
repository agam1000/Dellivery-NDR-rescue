
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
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


@dataclass
class Conversation:
    awb: str
    ndr_id: str
    reason_code: str
    normalized_reason: str
    language: str = "en"
    status: ConversationStatus = ConversationStatus.INITIATED
    collected_data: dict = field(default_factory=dict)
    conversation_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
