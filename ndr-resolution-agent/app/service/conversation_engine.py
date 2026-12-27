from datetime import datetime, timedelta, timezone

from app.models.conversation import (
    Conversation,
    ConversationStatus,
    validate_transition,
)
from app.models.message import Message, MessageDirection, MessageStatus
from app.service.conversation_store import ConversationStore
from app.service.reason_mapper import normalize_reason_code
from app.service.message_templates import (
    get_message_template,
    get_clarification_template,
    get_escalation_template,
    get_no_promise_template,
    get_reminder_template,
)
from app.service.outbound_messaging import OutboundMessagingService
from app.service.information_collector import (
    collect_information,
    validate_extracted_intent,
)
from app.service.intent_extractor import IntentExtractorService
from app.service.opt_out_service import OptOutService


class ConversationEngine:

    def __init__(
        self,
        store=None,
        messaging_service=None,
        opt_out_service=None,
        intent_extractor=None,
        max_clarification_attempts: int = 2,
    ):
        self.store = store or ConversationStore()
        self.messaging_service = messaging_service or OutboundMessagingService()
        self.opt_out_service = opt_out_service or OptOutService()
        self.intent_extractor = intent_extractor or IntentExtractorService()
        self.max_clarification_attempts = max_clarification_attempts

    def _compute_customer_id(self, phone):
        if not phone or not hasattr(self.opt_out_service, "get_customer_id"):
            return None
        return self.opt_out_service.get_customer_id(phone)

    def _verify_customer_identity(self, conversation, phone):
        if not conversation.customer_id:
            return
        if not hasattr(self.opt_out_service, "get_customer_id"):
            return
        try:
            incoming_id = self.opt_out_service.get_customer_id(phone)
        except ValueError as exc:
            raise ValueError("Customer identity verification failed") from exc
        if incoming_id != conversation.customer_id:
            raise ValueError("Customer identity verification failed")

    def _dispatch_outbound(self, phone, message):
        if hasattr(self.messaging_service, "send_message"):
            return self.messaging_service.send_message(phone, message)
        return self.messaging_service.prepare_message(phone, message)

    def start_conversation(self, ndr):
        customer = ndr.get("customer", {})
        phone = customer.get("phone")
        normalized_reason = normalize_reason_code(ndr["reason_code"])
        language = customer.get("preferred_language") or "en"
        customer_id = self._compute_customer_id(phone)

        with self.store.transaction() as conn:
            existing = self.store.get_by_ndr_id(ndr["ndr_id"], conn=conn)
            if existing is not None:
                return existing

            conversation = Conversation(
                awb=ndr["awb"],
                ndr_id=ndr["ndr_id"],
                reason_code=ndr["reason_code"],
                normalized_reason=normalized_reason,
                language=language,
                status=ConversationStatus.INITIATED,
                customer_id=customer_id,
            )

            self.store.create_conversation(conversation, conn=conn)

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

            prepared_message = self._dispatch_outbound(
                phone,
                message,
            )

            if prepared_message is None:
                validate_transition(conversation.status, ConversationStatus.SUPPRESSED)
                conversation.status = ConversationStatus.SUPPRESSED
                self.store.update_conversation(conversation, conn=conn)
                return conversation

            self.store.add_message(prepared_message, conn=conn)

            validate_transition(
                conversation.status, ConversationStatus.WAITING_FOR_CUSTOMER
            )
            conversation.status = ConversationStatus.WAITING_FOR_CUSTOMER
            self.store.update_conversation(conversation, conn=conn)

            return conversation

    def process_customer_response(self, ndr_id, phone, response):
        with self.store.transaction() as conn:
            conversation = self.store.get_by_ndr_id(ndr_id, conn=conn)

            if conversation is None:
                raise ValueError("Conversation not found")

            self._verify_customer_identity(conversation, phone)

            terminal_states = {
                ConversationStatus.COMPLETED,
                ConversationStatus.CLOSED,
                ConversationStatus.SUPPRESSED,
                ConversationStatus.READY_FOR_VALIDATION,
            }

            if conversation.status in terminal_states:
                raise ValueError("Conversation cannot accept further responses")

            if self.opt_out_service.process_incoming_message(phone, response):
                validate_transition(
                    conversation.status, ConversationStatus.SUPPRESSED
                )
                conversation.status = ConversationStatus.SUPPRESSED
                self.store.update_conversation(conversation, conn=conn)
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

            self.store.add_message(inbound_message, conn=conn)

            validate_transition(
                conversation.status, ConversationStatus.COLLECTING_INFORMATION
            )
            conversation.status = ConversationStatus.COLLECTING_INFORMATION

            intent_result = self.intent_extractor.extract(
                conversation.normalized_reason,
                response,
                conversation.language,
            )

            if intent_result.is_abusive or intent_result.is_prompt_injection:
                reason = (
                    "abusive_message"
                    if intent_result.is_abusive
                    else "prompt_injection_detected"
                )
                escalation_msg = get_escalation_template(conversation.language)
                outbound_message = Message(
                    conversation_id=conversation.conversation_id,
                    direction=MessageDirection.OUTBOUND,
                    content=escalation_msg,
                    status=MessageStatus.PENDING,
                )
                prepared_message = self._dispatch_outbound(phone, outbound_message)
                if prepared_message is None:
                    validate_transition(conversation.status, ConversationStatus.SUPPRESSED)
                    conversation.status = ConversationStatus.SUPPRESSED
                    self.store.update_conversation(conversation, conn=conn)
                    return {
                        "status": "SUPPRESSED",
                        "message": None,
                        "conversation": conversation,
                    }
                self.store.add_message(prepared_message, conn=conn)
                validate_transition(conversation.status, ConversationStatus.NEEDS_REVIEW)
                conversation.status = ConversationStatus.NEEDS_REVIEW
                conversation.escalation_reason = reason
                self.store.update_conversation(conversation, conn=conn)
                return {
                    "status": "NEEDS_REVIEW",
                    "message": escalation_msg,
                    "conversation": conversation,
                    "reason": reason,
                }

            result = validate_extracted_intent(
                conversation.normalized_reason,
                intent_result,
                raw_response=response,
            )

            if not result["valid"]:
                conversation.invalid_attempt_count += 1
                if conversation.invalid_attempt_count >= self.max_clarification_attempts:
                    reason = "max_clarification_attempts_exceeded"
                    reply_text = get_escalation_template(conversation.language)
                    next_status = ConversationStatus.NEEDS_REVIEW
                    outcome_status = "NEEDS_REVIEW"
                    conversation.escalation_reason = reason
                elif intent_result.intent == "unsupported_request":
                    reply_text = get_no_promise_template(conversation.language)
                    next_status = ConversationStatus.WAITING_FOR_CUSTOMER
                    outcome_status = "INVALID_RESPONSE"
                else:
                    reply_text = get_clarification_template(conversation.language)
                    next_status = ConversationStatus.WAITING_FOR_CUSTOMER
                    outcome_status = "INVALID_RESPONSE"

                outbound_message = Message(
                    conversation_id=conversation.conversation_id,
                    direction=MessageDirection.OUTBOUND,
                    content=reply_text,
                    status=MessageStatus.PENDING,
                )

                prepared_message = self._dispatch_outbound(
                    phone,
                    outbound_message,
                )

                if prepared_message is None:
                    validate_transition(
                        conversation.status, ConversationStatus.SUPPRESSED
                    )
                    conversation.status = ConversationStatus.SUPPRESSED
                    self.store.update_conversation(conversation, conn=conn)

                    return {
                        "status": "SUPPRESSED",
                        "message": None,
                        "conversation": conversation,
                    }

                self.store.add_message(prepared_message, conn=conn)

                validate_transition(conversation.status, next_status)
                conversation.status = next_status
                self.store.update_conversation(conversation, conn=conn)

                return {
                    "status": outcome_status,
                    "message": reply_text,
                    "conversation": conversation,
                    "error": result["error"],
                }

            conversation.collected_data[result["field"]] = result["value"]
            if result.get("structured"):
                for k, v in result["structured"].items():
                    if v is not None:
                        conversation.collected_data[k] = v
            validate_transition(
                conversation.status, ConversationStatus.READY_FOR_VALIDATION
            )
            conversation.status = ConversationStatus.READY_FOR_VALIDATION

            self.store.update_conversation(conversation, conn=conn)

            return {
                "status": "READY_FOR_VALIDATION",
                "message": None,
                "conversation": conversation,
                "collected_data": conversation.collected_data,
            }

    def escalate_conversation(self, ndr_id: str, reason: str) -> Conversation:
        """Manually or automatically escalate a conversation to human review."""
        with self.store.transaction() as conn:
            conversation = self.store.get_by_ndr_id(ndr_id, conn=conn)
            if conversation is None:
                raise ValueError("Conversation not found")
            validate_transition(conversation.status, ConversationStatus.NEEDS_REVIEW)
            conversation.status = ConversationStatus.NEEDS_REVIEW
            conversation.escalation_reason = reason
            self.store.update_conversation(conversation, conn=conn)
            return conversation

    def process_timeouts(
        self,
        stale_after_minutes: int = 30,
        max_reminders: int = 1,
        phone_lookup=None,
        now=None,
    ) -> dict:
        """Send at most max_reminders to stale waiting conversations, then escalate."""
        reference_now = now or datetime.now(timezone.utc)
        cutoff = (reference_now - timedelta(minutes=stale_after_minutes)).isoformat()
        reminded = []
        escalated = []
        suppressed = []

        with self.store.transaction() as conn:
            stale = self.store.get_stale_waiting_conversations(cutoff, conn=conn)
            for conv in stale:
                if conv.reminder_count >= max_reminders:
                    validate_transition(conv.status, ConversationStatus.NEEDS_REVIEW)
                    conv.status = ConversationStatus.NEEDS_REVIEW
                    conv.escalation_reason = "customer_no_reply_timeout"
                    self.store.update_conversation(conv, conn=conn)
                    escalated.append(conv.ndr_id)
                    continue

                phone = phone_lookup(conv) if phone_lookup else None
                if not phone:
                    validate_transition(conv.status, ConversationStatus.NEEDS_REVIEW)
                    conv.status = ConversationStatus.NEEDS_REVIEW
                    conv.escalation_reason = "customer_no_reply_timeout"
                    self.store.update_conversation(conv, conn=conn)
                    escalated.append(conv.ndr_id)
                    continue

                reminder_text = get_reminder_template(conv.language)
                msg = Message(
                    conversation_id=conv.conversation_id,
                    direction=MessageDirection.OUTBOUND,
                    content=reminder_text,
                    status=MessageStatus.PENDING,
                )
                prepared = self._dispatch_outbound(phone, msg)
                if prepared is None:
                    validate_transition(conv.status, ConversationStatus.SUPPRESSED)
                    conv.status = ConversationStatus.SUPPRESSED
                    self.store.update_conversation(conv, conn=conn)
                    suppressed.append(conv.ndr_id)
                    continue

                self.store.add_message(prepared, conn=conn)
                conv.reminder_count += 1
                self.store.update_conversation(conv, conn=conn)
                reminded.append(conv.ndr_id)

        return {
            "reminded": reminded,
            "escalated": escalated,
            "suppressed": suppressed,
        }
