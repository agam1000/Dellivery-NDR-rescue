from datetime import datetime, timedelta, timezone
import sqlite3
from typing import Optional
import uuid
from pathlib import Path
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.db.models import IdempotencyOperationRecord


class IdempotencyStore:

    def __init__(
        self,
        db_path="data/idempotency.db",
        session_factory: Optional[sessionmaker] = None,
    ):
        self.session_factory = session_factory
        self.db_path = Path(db_path)

        if self.session_factory is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.db_path, timeout=30)

            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS operations (
                        operation_id TEXT PRIMARY KEY,
                        action TEXT NOT NULL,
                        idempotency_key TEXT NOT NULL UNIQUE,
                        status TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                conn.commit()

            finally:
                conn.close()

    def prepare(self, operation_id: str, action: str):
        """
        Atomically create or retrieve an operation.
        """
        if self.session_factory is not None:
            return self._prepare_sa(operation_id, action)

        conn = sqlite3.connect(self.db_path, timeout=30)

        try:
            conn.execute("BEGIN IMMEDIATE")

            existing = conn.execute(
                """
                SELECT operation_id, action, idempotency_key, status
                FROM operations
                WHERE operation_id = ?
                """,
                (operation_id,)
            ).fetchone()

            if existing:

                if existing[1] != action:
                    raise ValueError(
                        "Operation ID already used for another action"
                    )

                result = {
                    "operation_id": existing[0],
                    "action": existing[1],
                    "idempotency_key": existing[2],
                    "status": existing[3],
                    "is_new": False
                }

                conn.commit()
                return result

            key = str(uuid.uuid4())

            conn.execute(
                """
                INSERT INTO operations (
                    operation_id,
                    action,
                    idempotency_key,
                    status
                )
                VALUES (?, ?, ?, 'PENDING')
                """,
                (operation_id, action, key)
            )

            result = {
                "operation_id": operation_id,
                "action": action,
                "idempotency_key": key,
                "status": "PENDING",
                "is_new": True
            }

            conn.commit()
            return result

        except Exception:
            conn.rollback()
            raise

        finally:
            conn.close()

    def _prepare_sa(self, operation_id: str, action: str):
        session = self.session_factory()
        try:
            existing = session.get(IdempotencyOperationRecord, operation_id)
            if existing is not None:
                if existing.action != action:
                    raise ValueError("Operation ID already used for another action")
                return {
                    "operation_id": existing.operation_id,
                    "action": existing.action,
                    "idempotency_key": existing.idempotency_key,
                    "status": existing.status,
                    "is_new": False,
                }

            key = str(uuid.uuid4())
            now = datetime.now(timezone.utc)
            rec = IdempotencyOperationRecord(
                operation_id=operation_id,
                action=action,
                idempotency_key=key,
                status="PENDING",
                created_at=now,
                updated_at=now,
            )
            session.add(rec)
            try:
                session.commit()
                return {
                    "operation_id": operation_id,
                    "action": action,
                    "idempotency_key": key,
                    "status": "PENDING",
                    "is_new": True,
                }
            except IntegrityError:
                session.rollback()
                existing = session.get(IdempotencyOperationRecord, operation_id)
                if existing.action != action:
                    raise ValueError("Operation ID already used for another action")
                return {
                    "operation_id": existing.operation_id,
                    "action": existing.action,
                    "idempotency_key": existing.idempotency_key,
                    "status": existing.status,
                    "is_new": False,
                }
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def update_status(self, operation_id: str, status: str):

        allowed = {
            "PENDING",
            "CONFIRMED",
            "UNCERTAIN",
            "FAILED"
        }

        if status not in allowed:
            raise ValueError(f"Invalid operation status: {status}")

        if self.session_factory is not None:
            session = self.session_factory()
            try:
                rec = session.get(IdempotencyOperationRecord, operation_id)
                if rec is None:
                    raise ValueError(f"Operation not found: {operation_id}")
                rec.status = status
                rec.updated_at = datetime.now(timezone.utc)
                session.commit()
                return
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

        conn = sqlite3.connect(self.db_path, timeout=30)

        try:
            conn.execute("BEGIN IMMEDIATE")

            cursor = conn.execute(
                """
                UPDATE operations
                SET status = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE operation_id = ?
                """,
                (status, operation_id)
            )

            if cursor.rowcount == 0:
                raise ValueError(
                    f"Operation not found: {operation_id}"
                )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

        finally:
            conn.close()

    def get(self, operation_id: str):

        if self.session_factory is not None:
            session = self.session_factory()
            try:
                rec = session.get(IdempotencyOperationRecord, operation_id)
                if rec is None:
                    return None
                return {
                    "operation_id": rec.operation_id,
                    "action": rec.action,
                    "idempotency_key": rec.idempotency_key,
                    "status": rec.status,
                }
            finally:
                session.close()

        conn = sqlite3.connect(self.db_path, timeout=30)

        try:
            row = conn.execute(
                """
                SELECT operation_id, action, idempotency_key, status
                FROM operations
                WHERE operation_id = ?
                """,
                (operation_id,)
            ).fetchone()

        finally:
            conn.close()

        if row is None:
            return None

        return {
            "operation_id": row[0],
            "action": row[1],
            "idempotency_key": row[2],
            "status": row[3]
        }

    def mark_stale_pending_as_uncertain(self, stale_after_seconds=120):
        if stale_after_seconds <= 0:
            raise ValueError("stale_after_seconds must be positive")

        if self.session_factory is not None:
            session = self.session_factory()
            try:
                cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_after_seconds)
                stmt = (
                    update(IdempotencyOperationRecord)
                    .where(
                        IdempotencyOperationRecord.status == "PENDING",
                        IdempotencyOperationRecord.updated_at < cutoff,
                    )
                    .values(status="UNCERTAIN", updated_at=datetime.now(timezone.utc))
                )
                result = session.execute(stmt)
                session.commit()
                return result.rowcount
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

        conn = sqlite3.connect(self.db_path, timeout=30)

        try:
            conn.execute("BEGIN IMMEDIATE")

            cursor = conn.execute(
                """
                UPDATE operations
                SET status = 'UNCERTAIN',
                    updated_at = CURRENT_TIMESTAMP
                WHERE status = 'PENDING'
                AND updated_at < datetime('now', ?)
                """,
                (f"-{stale_after_seconds} seconds",)
            )

            conn.commit()
            return cursor.rowcount

        except Exception:
            conn.rollback()
            raise

        finally:
            conn.close()
