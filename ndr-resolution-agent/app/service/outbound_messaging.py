from app.models.message import Message, MessageDirection
from app.service.opt_out_service import OptOutService


class OutboundMessagingService:

    def __init__(self, opt_out_service=None):
        self.opt_out_service = opt_out_service or OptOutService()

    def prepare_message(self, phone, message):
        if not isinstance(message, Message):
            raise TypeError("Expected a Message instance")

        if message.direction != MessageDirection.OUTBOUND:
            raise ValueError("Only outbound messages are allowed")

        if not self.opt_out_service.can_send_message(phone):
            return None

        return message
