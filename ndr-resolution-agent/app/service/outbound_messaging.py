from app.models.message import Message, MessageDirection, MessageStatus
from app.service.opt_out_service import OptOutService


class OutboundMessagingService:

    def __init__(self, opt_out_service=None, adapter=None):
        self.opt_out_service = opt_out_service or OptOutService()
        self.adapter = adapter

    def prepare_message(self, phone, message):
        if not isinstance(message, Message):
            raise TypeError("Expected a Message instance")

        if message.direction != MessageDirection.OUTBOUND:
            raise ValueError("Only outbound messages are allowed")

        if not self.opt_out_service.can_send_message(phone):
            return None

        return message

    def send_message(self, phone, message, max_retries=2):
        """Verify opt-out immediately before sending, then dispatch via adapter if configured."""
        prepared = self.prepare_message(phone, message)
        if prepared is None:
            return None

        if self.adapter is None:
            return prepared

        attempts = max(1, max_retries + 1)
        result = None
        for _ in range(attempts):
            # Re-verify opt-out right before each send attempt.
            if not self.opt_out_service.can_send_message(phone):
                return None
            result = self.adapter.send_message(
                phone,
                prepared.content,
                metadata={"conversation_id": prepared.conversation_id},
            )
            if result.success or not result.retryable:
                break

        if result is not None and result.success:
            prepared.status = MessageStatus.SENT
            prepared.provider_message_id = result.provider_message_id
        else:
            prepared.status = MessageStatus.FAILED

        return prepared
