from datetime import date
from typing import Optional

from app.db.repository import NDRRepository
from app.models.conversation import ConversationStatus, validate_transition
from app.service.conversation_store import ConversationStore
from app.service.tms_client import (
    OperationAlreadyProcessedError,
    TMSClient,
    UncertainWriteError,
)


class ResolutionService:
    """Validates collected NDR resolutions against business & brand rules and executes safe TMS writes."""

    def __init__(
        self,
        repository: NDRRepository,
        conversation_store: ConversationStore,
        tms_client: Optional[TMSClient] = None,
    ):
        self.repository = repository
        self.conversation_store = conversation_store
        self.tms_client = tms_client

    def resolve(
        self,
        ndr_id: str,
        brand_policy=None,
        today: Optional[date] = None,
    ) -> dict:
        ndr = self.repository.get_ndr(ndr_id)
        if ndr is None:
            raise ValueError(f"NDR not found: {ndr_id}")

        conv = self.conversation_store.get_by_ndr_id(ndr_id)
        if conv is None:
            raise ValueError(f"Conversation not found for NDR: {ndr_id}")

        if conv.status == ConversationStatus.SUPPRESSED:
            return self._execute_tms_action(
                ndr=ndr,
                conv=conv,
                action="opt_out",
                payload={"reason": "CUSTOMER_STOP"},
            )

        if conv.status != ConversationStatus.READY_FOR_VALIDATION:
            raise ValueError(
                f"Conversation {conv.conversation_id} is in status {conv.status.value}, not READY_FOR_VALIDATION"
            )

        action, payload, errors = self._decide_and_validate(
            ndr=ndr,
            conv=conv,
            brand_policy=brand_policy,
            today=today or date.today(),
        )

        if errors:
            self.repository.record_decision(
                ndr_id=ndr_id,
                action=action,
                payload=payload,
                validation_status="REJECTED",
                validation_errors=errors,
                conversation_id=conv.conversation_id,
            )
            self._escalate(ndr_id, conv, reason="; ".join(errors))
            return {
                "status": "ESCALATED",
                "action": action,
                "errors": errors,
            }

        self.repository.record_decision(
            ndr_id=ndr_id,
            action=action,
            payload=payload,
            validation_status="APPROVED",
            conversation_id=conv.conversation_id,
        )

        return self._execute_tms_action(ndr=ndr, conv=conv, action=action, payload=payload)

    def _decide_and_validate(self, ndr, conv, brand_policy, today: date):
        data = conv.collected_data or {}
        reason = conv.normalized_reason
        errors = []

        if data.get("action") == "rto" or data.get("wants_order") is False:
            action = "rto"
            payload = {"reason": "CUSTOMER_REFUSED"}
        elif data.get("action") == "prepaid" or data.get("payment_mode_switch") == "PREPAID":
            action = "prepaid"
            payload = {"payment_mode": "PREPAID"}
            if ndr.payment_mode != "COD":
                errors.append("Shipment is not COD")
        elif reason == "ADDRESS_CLARIFICATION":
            action = "address_update"
            line1 = data.get("line1") or data.get("corrected_address")
            pincode = data.get("pincode")
            landmark = data.get("landmark")
            if not line1:
                errors.append("Missing corrected address line1")
            if pincode and self.tms_client is not None:
                try:
                    serviceability = self.tms_client.check_pincode(str(pincode))
                    if not serviceability.get("serviceable", True):
                        errors.append(f"Pincode {pincode} is not serviceable")
                except Exception as exc:
                    errors.append(f"Pincode check failed: {exc}")
            payload = {"line1": line1, "landmark": landmark, "pincode": pincode}
        elif reason in ("CONTACT_UNAVAILABLE", "DELIVERY_RESCHEDULE"):
            action = "reattempt"
            pref_date = data.get("preferred_date")
            slot = data.get("slot") or "morning"
            if pref_date:
                try:
                    d = date.fromisoformat(pref_date)
                    delta = (d - today).days
                    if delta < 0 or delta > 3:
                        errors.append("Reattempt date outside 0-3 day window")
                    if d.weekday() == 6:
                        errors.append("Sunday delivery is not permitted")
                except ValueError:
                    errors.append("Invalid preferred_date")
            payload = {
                "preferred_date": pref_date,
                "slot": slot,
                "preferred_time": data.get("preferred_time"),
            }
        elif reason == "ORDER_CONFIRMATION" and data.get("wants_order") is True:
            action = "reattempt"
            payload = {"slot": "morning"}
        elif reason == "PAYMENT_READINESS" and data.get("payment_ready") is True:
            action = "reattempt"
            payload = {"slot": "morning"}
        else:
            action = "escalate"
            payload = {}
            errors.append("Insufficient information to determine resolution")

        if brand_policy is not None and not errors:
            if not brand_policy.is_action_permitted(action):
                errors.append(
                    f"Action '{action}' is not permitted by brand policy '{brand_policy.brand_name}'"
                )

        return action, payload, errors

    def _execute_tms_action(self, ndr, conv, action: str, payload: dict) -> dict:
        if self.tms_client is None:
            raise ValueError("TMSClient is required to execute TMS write-back")

        operation_id = f"{ndr.ndr_id}:{action}"
        dispatch = {
            "reattempt": self.tms_client.schedule_reattempt,
            "address_update": self.tms_client.update_address,
            "prepaid": self.tms_client.update_payment_mode,
            "rto": self.tms_client.confirm_rto,
            "opt_out": self.tms_client.opt_out,
        }
        fn = dispatch.get(action)
        if fn is None:
            self._escalate(ndr.ndr_id, conv, reason=f"Unsupported action: {action}")
            return {"status": "ESCALATED", "action": action, "errors": ["Unsupported action"]}

        try:
            response = fn(ndr.awb, payload, operation_id)
            op_record = self.tms_client.idempotency_store.get(operation_id)
            idem_key = op_record["idempotency_key"] if op_record else operation_id

            self.repository.upsert_tms_operation(
                operation_id=operation_id,
                ndr_id=ndr.ndr_id,
                awb=ndr.awb,
                action=action,
                idempotency_key=idem_key,
                status="CONFIRMED",
                request_payload=payload,
                response_payload=response if isinstance(response, dict) else {"result": response},
            )
            self.repository.record_event(
                ndr_id=ndr.ndr_id,
                event_type="tms_write_confirmed",
                actor="tms",
                details={"operation_id": operation_id, "action": action},
                idempotency_key=f"tms_confirmed:{operation_id}",
            )

            target_ndr_status = "SUPPRESSED" if action == "opt_out" else "RESOLVED"
            self.repository.update_ndr_status(
                ndr.ndr_id,
                target_ndr_status,
                actor="system",
                details={"action": action, "operation_id": operation_id},
            )
            if conv.status != ConversationStatus.SUPPRESSED:
                validate_transition(conv.status, ConversationStatus.COMPLETED)
                conv.status = ConversationStatus.COMPLETED
                self.conversation_store.update_conversation(conv)

            return {
                "status": target_ndr_status,
                "action": action,
                "operation_id": operation_id,
                "response": response,
            }

        except OperationAlreadyProcessedError as exc:
            return {
                "status": "DUPLICATE_PREVENTED",
                "action": action,
                "operation_id": operation_id,
                "error": str(exc),
            }

        except UncertainWriteError as exc:
            self.repository.upsert_tms_operation(
                operation_id=operation_id,
                ndr_id=ndr.ndr_id,
                awb=ndr.awb,
                action=action,
                idempotency_key=exc.idempotency_key,
                status="UNCERTAIN",
                request_payload=payload,
                error_message=str(exc),
            )
            self.repository.record_event(
                ndr_id=ndr.ndr_id,
                event_type="tms_write_uncertain",
                actor="tms",
                details={"operation_id": operation_id, "idempotency_key": exc.idempotency_key},
            )
            self._escalate(ndr.ndr_id, conv, reason=f"Uncertain TMS write: {operation_id}")
            return {
                "status": "UNCERTAIN",
                "action": action,
                "operation_id": operation_id,
                "error": str(exc),
            }

        except Exception as exc:
            op_record = self.tms_client.idempotency_store.get(operation_id)
            idem_key = op_record["idempotency_key"] if op_record else operation_id
            self.repository.upsert_tms_operation(
                operation_id=operation_id,
                ndr_id=ndr.ndr_id,
                awb=ndr.awb,
                action=action,
                idempotency_key=idem_key,
                status="FAILED",
                request_payload=payload,
                error_message=str(exc),
            )
            self.repository.record_event(
                ndr_id=ndr.ndr_id,
                event_type="tms_write_failed",
                actor="tms",
                details={"operation_id": operation_id, "error": str(exc)},
            )
            self._escalate(ndr.ndr_id, conv, reason=f"TMS write failed: {exc}")
            return {
                "status": "FAILED",
                "action": action,
                "operation_id": operation_id,
                "error": str(exc),
            }

    def _escalate(self, ndr_id: str, conv, reason: str) -> None:
        self.repository.update_ndr_status(
            ndr_id,
            "ESCALATED",
            actor="system",
            details={"reason": reason},
        )
        if conv.status not in (
            ConversationStatus.COMPLETED,
            ConversationStatus.SUPPRESSED,
            ConversationStatus.CLOSED,
            ConversationStatus.NEEDS_REVIEW,
        ):
            validate_transition(conv.status, ConversationStatus.NEEDS_REVIEW)
            conv.status = ConversationStatus.NEEDS_REVIEW
            conv.escalation_reason = reason
            self.conversation_store.update_conversation(conv)
