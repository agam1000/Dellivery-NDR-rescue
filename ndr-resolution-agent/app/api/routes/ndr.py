from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.container import get_container
from app.core.security import AuthContext, require_role
from app.models.conversation import ConversationStatus, validate_transition

router = APIRouter()


class CustomerInput(BaseModel):
    name: Optional[str] = None
    phone: str = Field(..., min_length=5, max_length=32)
    preferred_language: Optional[str] = "en"


class AddressInput(BaseModel):
    line1: Optional[str] = None
    city: Optional[str] = None
    pincode: Optional[str] = None


class NDRIngestRequest(BaseModel):
    ndr_id: str = Field(..., min_length=1, max_length=64)
    awb: str = Field(..., min_length=1, max_length=64)
    brand: str = Field(default="default", max_length=128)
    reason_code: str = Field(..., min_length=1, max_length=64)
    courier_remark: Optional[str] = None
    attempt_no: int = Field(default=1, ge=1)
    attempted_at: Optional[str] = None
    payment_mode: str = Field(default="COD", max_length=32)
    cod_amount: int = Field(default=0, ge=0)
    customer: CustomerInput
    address: Optional[AddressInput] = None
    items: List[Dict[str, Any]] = Field(default_factory=list)


class CustomerMessageRequest(BaseModel):
    phone: str = Field(..., min_length=5, max_length=32)
    message: str = Field(..., max_length=2000)


class EscalateRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=256)


class InterveneRequest(BaseModel):
    action: str = Field(..., pattern="^(retry_resolution|mark_resolved|close)$")
    note: Optional[str] = Field(default=None, max_length=512)


def _serialize_conversation(conv) -> Optional[dict]:
    if conv is None:
        return None
    return {
        "conversation_id": conv.conversation_id,
        "ndr_id": conv.ndr_id,
        "awb": conv.awb,
        "reason_code": conv.reason_code,
        "normalized_reason": conv.normalized_reason,
        "language": conv.language,
        "status": conv.status.value,
        "collected_data": conv.collected_data,
        "reminder_count": conv.reminder_count,
        "invalid_attempt_count": conv.invalid_attempt_count,
        "escalation_reason": conv.escalation_reason,
        "created_at": conv.created_at.isoformat(),
        "updated_at": conv.updated_at.isoformat(),
    }


def _serialize_message(msg) -> dict:
    return {
        "message_id": msg.message_id,
        "conversation_id": msg.conversation_id,
        "direction": msg.direction.value,
        "content": msg.content,
        "status": msg.status.value,
        "provider_message_id": msg.provider_message_id,
        "created_at": msg.created_at.isoformat(),
    }


@router.post("/ndrs/ingest")
def ingest_ndr(
    payload: NDRIngestRequest,
    auth: AuthContext = Depends(require_role("operator")),
):
    container = get_container()
    ndr_dict = payload.model_dump()
    try:
        customer_id = container.opt_out_service.get_customer_id(payload.customer.phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid customer phone: {exc}") from exc

    record, created = container.repository.ingest_ndr(ndr_dict, customer_id=customer_id)
    conv = container.conversation_engine.start_conversation(ndr_dict)
    if created:
        new_status = "SUPPRESSED" if conv.status == ConversationStatus.SUPPRESSED else "IN_PROGRESS"
        container.repository.update_ndr_status(
            record.ndr_id,
            new_status,
            actor="system",
            details={"conversation_status": conv.status.value},
        )
    container.repository.record_audit(
        actor=auth.actor,
        role=auth.role,
        action="ingest_ndr",
        resource_type="ndr",
        resource_id=record.ndr_id,
        details={"created": created},
    )
    return {
        "ndr_id": record.ndr_id,
        "awb": record.awb,
        "created": created,
        "conversation_status": conv.status.value,
    }


@router.get("/ndrs")
def list_ndrs(
    search: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    brand: Optional[str] = Query(None),
    reason: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    auth: AuthContext = Depends(require_role("viewer")),
):
    container = get_container()
    records = container.repository.list_ndrs(
        search=search,
        status=status,
        brand=brand,
        reason=reason,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [
            {
                "ndr_id": r.ndr_id,
                "awb": r.awb,
                "brand": r.brand,
                "reason_code": r.reason_code,
                "normalized_reason": r.normalized_reason,
                "payment_mode": r.payment_mode,
                "cod_amount": r.cod_amount,
                "attempt_no": r.attempt_no,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
                "updated_at": r.updated_at.isoformat(),
            }
            for r in records
        ]
    }


@router.get("/ndrs/{ndr_id}")
def get_ndr_detail(
    ndr_id: str,
    auth: AuthContext = Depends(require_role("viewer")),
):
    container = get_container()
    ndr = container.repository.get_ndr(ndr_id)
    if ndr is None:
        raise HTTPException(status_code=404, detail="NDR not found")

    conv = container.conv_store.get_by_ndr_id(ndr_id)
    messages = container.conv_store.get_messages(conv.conversation_id) if conv else []
    decisions = container.repository.get_decisions(ndr_id)
    tms_ops = container.repository.get_tms_operations(ndr_id)
    events = container.repository.get_events(ndr_id)

    return {
        "ndr": {
            "ndr_id": ndr.ndr_id,
            "awb": ndr.awb,
            "brand": ndr.brand,
            "reason_code": ndr.reason_code,
            "normalized_reason": ndr.normalized_reason,
            "payment_mode": ndr.payment_mode,
            "cod_amount": ndr.cod_amount,
            "attempt_no": ndr.attempt_no,
            "status": ndr.status,
            "sanitized_details": ndr.raw_payload_sanitized,
        },
        "conversation": _serialize_conversation(conv),
        "messages": [_serialize_message(m) for m in messages],
        "decisions": [
            {
                "decision_id": d.decision_id,
                "action": d.action,
                "payload": d.payload,
                "validation_status": d.validation_status,
                "validation_errors": d.validation_errors,
                "created_at": d.created_at.isoformat(),
            }
            for d in decisions
        ],
        "tms_operations": [
            {
                "operation_id": op.operation_id,
                "action": op.action,
                "status": op.status,
                "idempotency_key": op.idempotency_key,
                "error_message": op.error_message,
                "created_at": op.created_at.isoformat(),
                "updated_at": op.updated_at.isoformat(),
            }
            for op in tms_ops
        ],
        "timeline": [
            {
                "event_id": e.event_id,
                "event_type": e.event_type,
                "actor": e.actor,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "details": e.details,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
    }


@router.get("/conversations/{ndr_id}")
def get_conversation(
    ndr_id: str,
    auth: AuthContext = Depends(require_role("viewer")),
):
    container = get_container()
    conv = container.conv_store.get_by_ndr_id(ndr_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return _serialize_conversation(conv)


@router.get("/conversations/{ndr_id}/history")
def get_conversation_history(
    ndr_id: str,
    auth: AuthContext = Depends(require_role("viewer")),
):
    container = get_container()
    conv = container.conv_store.get_by_ndr_id(ndr_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = container.conv_store.get_messages(conv.conversation_id)
    return {
        "conversation": _serialize_conversation(conv),
        "messages": [_serialize_message(m) for m in messages],
    }


@router.post("/conversations/{ndr_id}/messages")
def ingest_customer_message(
    ndr_id: str,
    payload: CustomerMessageRequest,
    auth: AuthContext = Depends(require_role("operator")),
):
    container = get_container()
    try:
        outcome = container.conversation_engine.process_customer_response(
            ndr_id, payload.phone, payload.message
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    container.repository.record_event(
        ndr_id=ndr_id,
        event_type="customer_message_processed",
        actor="customer",
        details={"outcome": outcome["status"]},
    )
    if outcome["status"] == "SUPPRESSED":
        container.repository.update_ndr_status(ndr_id, "SUPPRESSED", actor="customer")
    elif outcome["status"] == "NEEDS_REVIEW":
        container.repository.update_ndr_status(
            ndr_id,
            "ESCALATED",
            actor="system",
            details={"reason": outcome.get("reason")},
        )

    return {
        "status": outcome["status"],
        "reply": outcome.get("message"),
        "conversation": _serialize_conversation(outcome["conversation"]),
    }


@router.post("/ndrs/{ndr_id}/resolve")
def resolve_ndr(
    ndr_id: str,
    auth: AuthContext = Depends(require_role("operator")),
):
    container = get_container()
    ndr = container.repository.get_ndr(ndr_id)
    if ndr is None:
        raise HTTPException(status_code=404, detail="NDR not found")

    brand_policy = container.brand_store.get_policy(ndr.brand)
    try:
        result = container.resolution_service.resolve(ndr_id, brand_policy=brand_policy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    container.repository.record_audit(
        actor=auth.actor,
        role=auth.role,
        action="resolve_ndr",
        resource_type="ndr",
        resource_id=ndr_id,
        details={"status": result.get("status"), "action": result.get("action")},
    )
    return result


@router.post("/ndrs/{ndr_id}/escalate")
def escalate_ndr(
    ndr_id: str,
    payload: EscalateRequest,
    auth: AuthContext = Depends(require_role("operator")),
):
    container = get_container()
    ndr = container.repository.get_ndr(ndr_id)
    if ndr is None:
        raise HTTPException(status_code=404, detail="NDR not found")

    try:
        conv = container.conversation_engine.escalate_conversation(ndr_id, payload.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    container.repository.update_ndr_status(
        ndr_id,
        "ESCALATED",
        actor=auth.actor,
        details={"reason": payload.reason},
    )
    container.repository.record_audit(
        actor=auth.actor,
        role=auth.role,
        action="escalate_ndr",
        resource_type="ndr",
        resource_id=ndr_id,
        details={"reason": payload.reason},
    )
    return {"status": "ESCALATED", "conversation": _serialize_conversation(conv)}


@router.post("/ndrs/{ndr_id}/intervene")
def intervene_ndr(
    ndr_id: str,
    payload: InterveneRequest,
    auth: AuthContext = Depends(require_role("operator")),
):
    container = get_container()
    ndr = container.repository.get_ndr(ndr_id)
    if ndr is None:
        raise HTTPException(status_code=404, detail="NDR not found")

    ops = container.repository.get_tms_operations(ndr_id)
    has_uncertain = any(op.status == "UNCERTAIN" for op in ops)

    if payload.action == "retry_resolution":
        if has_uncertain:
            raise HTTPException(
                status_code=409,
                detail="Cannot retry: an UNCERTAIN TMS write exists and requires manual reconciliation",
            )
        brand_policy = container.brand_store.get_policy(ndr.brand)
        try:
            result = container.resolution_service.resolve(ndr_id, brand_policy=brand_policy)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    elif payload.action == "mark_resolved":
        container.repository.update_ndr_status(
            ndr_id, "RESOLVED", actor=auth.actor, details={"note": payload.note}
        )
        result = {"status": "RESOLVED"}
    else:
        return close_ndr(ndr_id, auth=auth)

    container.repository.record_audit(
        actor=auth.actor,
        role=auth.role,
        action=f"intervene:{payload.action}",
        resource_type="ndr",
        resource_id=ndr_id,
        details={"note": payload.note},
    )
    return result


@router.post("/ndrs/{ndr_id}/close")
def close_ndr(
    ndr_id: str,
    auth: AuthContext = Depends(require_role("operator")),
):
    container = get_container()
    ndr = container.repository.get_ndr(ndr_id)
    if ndr is None:
        raise HTTPException(status_code=404, detail="NDR not found")

    conv = container.conv_store.get_by_ndr_id(ndr_id)
    if conv is not None and conv.status not in (
        ConversationStatus.COMPLETED,
        ConversationStatus.SUPPRESSED,
        ConversationStatus.CLOSED,
    ):
        validate_transition(conv.status, ConversationStatus.CLOSED)
        conv.status = ConversationStatus.CLOSED
        container.conv_store.update_conversation(conv)

    container.repository.update_ndr_status(ndr_id, "CLOSED", actor=auth.actor)
    container.repository.record_audit(
        actor=auth.actor,
        role=auth.role,
        action="close_ndr",
        resource_type="ndr",
        resource_id=ndr_id,
    )
    return {"status": "CLOSED", "ndr_id": ndr_id}


@router.get("/tms-operations")
def list_tms_operations(
    ndr_id: Optional[str] = Query(None),
    auth: AuthContext = Depends(require_role("viewer")),
):
    container = get_container()
    ops = container.repository.get_tms_operations(ndr_id=ndr_id)
    return {
        "items": [
            {
                "operation_id": op.operation_id,
                "ndr_id": op.ndr_id,
                "awb": op.awb,
                "action": op.action,
                "status": op.status,
                "idempotency_key": op.idempotency_key,
                "error_message": op.error_message,
                "created_at": op.created_at.isoformat(),
                "updated_at": op.updated_at.isoformat(),
            }
            for op in ops
        ]
    }


@router.get("/ndrs/{ndr_id}/timeline")
def get_ndr_timeline(
    ndr_id: str,
    auth: AuthContext = Depends(require_role("viewer")),
):
    container = get_container()
    if container.repository.get_ndr(ndr_id) is None:
        raise HTTPException(status_code=404, detail="NDR not found")
    events = container.repository.get_events(ndr_id)
    return {
        "ndr_id": ndr_id,
        "events": [
            {
                "event_id": e.event_id,
                "event_type": e.event_type,
                "actor": e.actor,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "details": e.details,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
    }


@router.get("/metrics")
def get_metrics(auth: AuthContext = Depends(require_role("viewer"))):
    container = get_container()
    metrics = container.repository.get_overview_metrics()
    metrics["llm_token_usage"] = container.intent_extractor.token_totals
    return metrics
