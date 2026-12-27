from app.models.conversation import Conversation, ConversationStatus
from app.models.message import Message, MessageDirection, MessageStatus
from app.service.conversation_store import ConversationStore
from app.service.reason_mapper import normalize_reason_code
from app.service.message_templates import (
    get_message_template,
    get_clarification_template,
)
from app.service.outbound_messaging import OutboundMessagingService
from app.service.information_collector import collect_information
from app.service.opt_out_service import OptOutService


class ConversationEngine:

    def __init__(
        self,
        store=None,
        messaging_service=None,
        opt_out_service=None,
    ):
        self.store = store or ConversationStore()
        self.messaging_service = messaging_service or OutboundMessagingService()
        self.opt_out_service = opt_out_service or OptOutService()

    def start_conversation(self, ndr):
        existing = self.store.get_by_ndr_id(ndr["ndr_id"])

        if existing is not None:
            return existing

        normalized_reason = normalize_reason_code(ndr["reason_code"])
        customer = ndr.get("customer", {})
        language = customer.get("preferred_language") or "en"

        conversation = Conversation(
            awb=ndr["awb"],
            ndr_id=ndr["ndr_id"],
            reason_code=ndr["reason_code"],
            normalized_reason=normalized_reason,
            language=language,
            status=ConversationStatus.INITIATED,
        )

        self.store.create_conversation(conversation)

        initial_message = get_message_template(
            normalized_reason,
            language,
        )

        message = Message(
            conversation_id=conversation.conversation_id,
            direction=MessageDirection.OUTBOUND,
            content=initial_message,
            status=MessageStatus.PENDING,
        )

        phone = customer.get("phone")

        prepared_message = self.messaging_service.prepare_message(
            phone,
            message,
        )

        if prepared_message is None:
            conversation.status = ConversationStatus.SUPPRESSED
            self.store.update_conversation(conversation)
            return conversation

        self.store.add_message(prepared_message)

        conversation.status = ConversationStatus.WAITING_FOR_CUSTOMER
        self.store.update_conversation(conversation)

        return conversation

    def process_customer_response(self, ndr_id, phone, response):
        conversation = self.store.get_by_ndr_id(ndr_id)

        if conversation is None:
            raise ValueError("Conversation not found")

        terminal_states = {
            ConversationStatus.COMPLETED,
            ConversationStatus.CLOSED,
            ConversationStatus.SUPPRESSED,
            ConversationStatus.READY_FOR_VALIDATION,
        }

        if conversation.status in terminal_states:
            raise ValueError("Conversation cannot accept further responses")

        if self.opt_out_service.process_incoming_message(phone, response):
            conversation.status = ConversationStatus.SUPPRESSED
            self.store.update_conversation(conversation)
            return {
                "status": "SUPPRESSED",
                "message": None,
                "conversation": conversation,
            }

        inbound_message = Message(
            conversation_id=conversation.conversation_id,
            direction=MessageDirection.INBOUND,
            content=response,
            status=MessageStatus.RECEIVED,
        )

        self.store.add_message(inbound_message)

        conversation.status = ConversationStatus.COLLECTING_INFORMATION

        result = collect_information(
            conversation.normalized_reason,
            response,
        )

        if not result["valid"]:
            clarification = get_clarification_template(
                conversation.language
            )

            outbound_message = Message(
                conversation_id=conversation.conversation_id,
                direction=MessageDirection.OUTBOUND,
                content=clarification,
                status=MessageStatus.PENDING,
            )

            prepared_message = self.messaging_service.prepare_message(
                phone,
                outbound_message,
            )

            if prepared_message is None:
                conversation.status = ConversationStatus.SUPPRESSED
                self.store.update_conversation(conversation)

                return {
                    "status": "SUPPRESSED",
                    "message": None,
                    "conversation": conversation,
                }

            self.store.add_message(prepared_message)

            conversation.status = ConversationStatus.WAITING_FOR_CUSTOMER
            self.store.update_conversation(conversation)

            return {
                "status": "INVALID_RESPONSE",
                "message": clarification,
                "conversation": conversation,
                "error": result["error"],
            }

        conversation.collected_data[result["field"]] = result["value"]
        conversation.status = ConversationStatus.READY_FOR_VALIDATION

        self.store.update_conversation(conversation)

        return {
            "status": "READY_FOR_VALIDATION",
            "message": None,
            "conversation": conversation,
            "collected_data": conversation.collected_data,
        }
