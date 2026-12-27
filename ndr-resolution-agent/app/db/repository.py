from contextlib import contextmanager
from typing import Any, Dict, List, Optional
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    AuditLogRecord,
    ConversationRecord,
    EventTimelineRecord,
    NDRRecord,
    ResolutionDecisionRecord,
    TMSOperationRecord,
)
from app.service.reason_mapper import normalize_reason_code


def sanitize_ndr_payload(ndr: dict) -> dict:
    """Strip sensitive customer PII (phone, name, street address) before persistence."""
    customer = ndr.get("customer") or {}
    address = ndr.get("address") or {}
    return {
        "ndr_id": ndr.get("ndr_id"),
        "awb": ndr.get("awb"),
        "brand": ndr.get("brand", "default"),
        "reason_code": ndr.get("reason_code"),
        "courier_remark": ndr.get("courier_remark"),
        "attempt_no": ndr.get("attempt_no", 1),
        "attempted_at": ndr.get("attempted_at"),
        "payment_mode": ndr.get("payment_mode", "COD"),
        "cod_amount": ndr.get("cod_amount", 0),
        "preferred_language": customer.get("preferred_language"),
        "city": address.get("city"),
        "pincode": address.get("pincode"),
        "items": ndr.get("items", []),
    }


class NDRRepository:
    """Transactional SQLAlchemy repository for NDRs, decisions, TMS ops, and event timelines."""

    def __init__(self, session_factory: sessionmaker):
        self.session_factory = session_factory

    @contextmanager
    def session_scope(self):
        session: Session = self.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def ingest_ndr(
        self,
        ndr: dict,
        customer_id: Optional[str] = None,
    ) -> tuple[NDRRecord, bool]:
        """Insert an NDR idempotently. Returns (record, created)."""
        ndr_id = ndr["ndr_id"]
        with self.session_scope() as session:
            existing = session.get(NDRRecord, ndr_id)
            if existing is not None:
                return existing, False

            normalized = normalize_reason_code(ndr.get("reason_code"))
            record = NDRRecord(
                ndr_id=ndr_id,
                awb=ndr["awb"],
                brand=ndr.get("brand") or "default",
                reason_code=ndr.get("reason_code") or "UNKNOWN",
                normalized_reason=normalized,
                payment_mode=ndr.get("payment_mode") or "COD",
                cod_amount=int(ndr.get("cod_amount") or 0),
                attempt_no=int(ndr.get("attempt_no") or 1),
                attempted_at=ndr.get("attempted_at"),
                customer_id=customer_id,
                status="OPEN",
                raw_payload_sanitized=sanitize_ndr_payload(ndr),
            )
            session.add(record)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                existing = session.get(NDRRecord, ndr_id)
                return existing, False

            session.add(
                EventTimelineRecord(
                    ndr_id=ndr_id,
                    event_type="ndr_ingested",
                    actor="system",
                    from_status=None,
                    to_status="OPEN",
                    details={"awb": record.awb, "reason_code": record.reason_code},
                    idempotency_key=f"ingest:{ndr_id}",
                )
            )
            return record, True

    def get_ndr(self, ndr_id: str) -> Optional[NDRRecord]:
        with self.session_scope() as session:
            return session.get(NDRRecord, ndr_id)

    def update_ndr_status(
        self,
        ndr_id: str,
        to_status: str,
        actor: str = "system",
        details: Optional[dict] = None,
        event_idempotency_key: Optional[str] = None,
    ) -> NDRRecord:
        with self.session_scope() as session:
            record = session.get(NDRRecord, ndr_id)
            if record is None:
                raise ValueError(f"NDR not found: {ndr_id}")
            from_status = record.status
            record.status = to_status
            session.add(
                EventTimelineRecord(
                    ndr_id=ndr_id,
                    event_type="status_changed",
                    actor=actor,
                    from_status=from_status,
                    to_status=to_status,
                    details=details or {},
                    idempotency_key=event_idempotency_key,
                )
            )
            return record

    def record_event(
        self,
        ndr_id: str,
        event_type: str,
        actor: str = "system",
        from_status: Optional[str] = None,
        to_status: Optional[str] = None,
        details: Optional[dict] = None,
        idempotency_key: Optional[str] = None,
    ) -> bool:
        """Record an event timeline entry. Returns False if idempotency_key already exists."""
        with self.session_scope() as session:
            if idempotency_key:
                existing = session.execute(
                    select(EventTimelineRecord).where(
                        EventTimelineRecord.idempotency_key == idempotency_key
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return False

            session.add(
                EventTimelineRecord(
                    ndr_id=ndr_id,
                    event_type=event_type,
                    actor=actor,
                    from_status=from_status,
                    to_status=to_status,
                    details=details or {},
                    idempotency_key=idempotency_key,
                )
            )
            return True

    def record_decision(
        self,
        ndr_id: str,
        action: str,
        payload: dict,
        validation_status: str,
        validation_errors: Optional[list] = None,
        conversation_id: Optional[str] = None,
    ) -> ResolutionDecisionRecord:
        with self.session_scope() as session:
            # conversation_id FK only applies if ConversationRecord exists in SQLAlchemy DB
            valid_conv_id = None
            if conversation_id and session.get(ConversationRecord, conversation_id) is not None:
                valid_conv_id = conversation_id

            rec = ResolutionDecisionRecord(
                ndr_id=ndr_id,
                conversation_id=valid_conv_id,
                action=action,
                payload=payload,
                validation_status=validation_status,
                validation_errors=validation_errors or [],
            )
            session.add(rec)
            session.add(
                EventTimelineRecord(
                    ndr_id=ndr_id,
                    event_type="decision_recorded",
                    actor="system",
                    details={
                        "action": action,
                        "validation_status": validation_status,
                        "errors": validation_errors or [],
                    },
                )
            )
            session.flush()
            return rec

    def upsert_tms_operation(
        self,
        operation_id: str,
        ndr_id: str,
        awb: str,
        action: str,
        idempotency_key: str,
        status: str,
        request_payload: Optional[dict] = None,
        response_payload: Optional[dict] = None,
        error_message: Optional[str] = None,
    ) -> TMSOperationRecord:
        with self.session_scope() as session:
            rec = session.get(TMSOperationRecord, operation_id)
            if rec is None:
                rec = TMSOperationRecord(
                    operation_id=operation_id,
                    ndr_id=ndr_id,
                    awb=awb,
                    action=action,
                    idempotency_key=idempotency_key,
                    status=status,
                    request_payload=request_payload or {},
                    response_payload=response_payload,
                    error_message=error_message,
                )
                session.add(rec)
            else:
                rec.status = status
                if response_payload is not None:
                    rec.response_payload = response_payload
                if error_message is not None:
                    rec.error_message = error_message
            session.flush()
            return rec

    def get_tms_operation(self, operation_id: str) -> Optional[TMSOperationRecord]:
        with self.session_scope() as session:
            return session.get(TMSOperationRecord, operation_id)

    def get_events(self, ndr_id: str) -> List[EventTimelineRecord]:
        with self.session_scope() as session:
            return list(
                session.execute(
                    select(EventTimelineRecord)
                    .where(EventTimelineRecord.ndr_id == ndr_id)
                    .order_by(EventTimelineRecord.created_at.asc())
                ).scalars()
            )

    def get_decisions(self, ndr_id: str) -> List[ResolutionDecisionRecord]:
        with self.session_scope() as session:
            return list(
                session.execute(
                    select(ResolutionDecisionRecord)
                    .where(ResolutionDecisionRecord.ndr_id == ndr_id)
                    .order_by(ResolutionDecisionRecord.created_at.asc())
                ).scalars()
            )

    def get_tms_operations(self, ndr_id: Optional[str] = None) -> List[TMSOperationRecord]:
        with self.session_scope() as session:
            stmt = select(TMSOperationRecord)
            if ndr_id:
                stmt = stmt.where(TMSOperationRecord.ndr_id == ndr_id)
            stmt = stmt.order_by(TMSOperationRecord.created_at.desc())
            return list(session.execute(stmt).scalars())

    def list_ndrs(
        self,
        search: Optional[str] = None,
        status: Optional[str] = None,
        brand: Optional[str] = None,
        reason: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[NDRRecord]:
        with self.session_scope() as session:
            stmt = select(NDRRecord)
            if search:
                pattern = f"%{search.strip()}%"
                stmt = stmt.where(
                    or_(NDRRecord.ndr_id.ilike(pattern), NDRRecord.awb.ilike(pattern))
                )
            if status:
                stmt = stmt.where(NDRRecord.status == status)
            if brand:
                stmt = stmt.where(NDRRecord.brand == brand)
            if reason:
                stmt = stmt.where(
                    or_(
                        NDRRecord.reason_code == reason,
                        NDRRecord.normalized_reason == reason,
                    )
                )
            stmt = stmt.order_by(NDRRecord.created_at.desc()).limit(limit).offset(offset)
            return list(session.execute(stmt).scalars())

    def get_overview_metrics(self) -> Dict[str, Any]:
        with self.session_scope() as session:
            total = session.execute(select(func.count(NDRRecord.ndr_id))).scalar_one()
            rows = session.execute(
                select(NDRRecord.status, func.count(NDRRecord.ndr_id)).group_by(NDRRecord.status)
            ).all()
            by_status = {status: count for status, count in rows}

            op_rows = session.execute(
                select(TMSOperationRecord.status, func.count(TMSOperationRecord.operation_id)).group_by(
                    TMSOperationRecord.status
                )
            ).all()
            ops_by_status = {status: count for status, count in op_rows}

            return {
                "total_ndrs": total,
                "pending_ndrs": by_status.get("OPEN", 0),
                "in_progress": by_status.get("IN_PROGRESS", 0),
                "resolved": by_status.get("RESOLVED", 0),
                "escalated": by_status.get("ESCALATED", 0),
                "suppressed": by_status.get("SUPPRESSED", 0),
                "closed": by_status.get("CLOSED", 0),
                "failed_operations": ops_by_status.get("FAILED", 0),
                "uncertain_writes": ops_by_status.get("UNCERTAIN", 0),
                "confirmed_operations": ops_by_status.get("CONFIRMED", 0),
            }

    def record_audit(
        self,
        actor: str,
        role: str,
        action: str,
        resource_type: str,
        resource_id: str,
        details: Optional[dict] = None,
    ) -> AuditLogRecord:
        with self.session_scope() as session:
            rec = AuditLogRecord(
                actor=actor,
                role=role,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                details=details or {},
            )
            session.add(rec)
            session.flush()
            return rec
