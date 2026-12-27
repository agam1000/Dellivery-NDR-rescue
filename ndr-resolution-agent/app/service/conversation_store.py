import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager
from typing import Optional
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    ConversationRecord,
    MessageRecord,
    NDRRecord,
    WebhookEventRecord,
)
from app.models.conversation import (
    Conversation,
    ConversationStatus,
    validate_transition,
)
from app.models.message import (
    Message,
    MessageDirection,
    MessageStatus,
    validate_message_transition,
)


class ConversationStore:

    def __init__(
        self,
        db_path="data/conversations.db",
        session_factory: Optional[sessionmaker] = None,
    ):
        self.session_factory = session_factory
        self.db_path = Path(db_path)
        if self.session_factory is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._initialize_database()

    @contextmanager
    def _connect(self, immediate=False):
        conn = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")

        try:
            if immediate:
                conn.execute("BEGIN IMMEDIATE")
            else:
                conn.execute("BEGIN")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def _sa_session(self, conn=None):
        if conn is not None and isinstance(conn, Session):
            yield conn
            return
        session: Session = self.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @contextmanager
    def transaction(self, immediate=True):
        """Run multiple store operations in a single atomic transaction."""
        if self.session_factory is not None:
            with self._sa_session() as session:
                yield session
        else:
            with self._connect(immediate=immediate) as conn:
                yield conn

    def _initialize_database(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    ndr_id TEXT NOT NULL UNIQUE,
                    awb TEXT NOT NULL,
                    reason_code TEXT NOT NULL,
                    normalized_reason TEXT NOT NULL,
                    language TEXT NOT NULL,
                    status TEXT NOT NULL,
                    collected_data TEXT NOT NULL,
                    customer_id TEXT,
                    reminder_count INTEGER NOT NULL DEFAULT 0,
                    invalid_attempt_count INTEGER NOT NULL DEFAULT 0,
                    escalation_reason TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(conversations)").fetchall()
            }
            if "customer_id" not in columns:
                conn.execute("ALTER TABLE conversations ADD COLUMN customer_id TEXT")
            if "reminder_count" not in columns:
                conn.execute("ALTER TABLE conversations ADD COLUMN reminder_count INTEGER NOT NULL DEFAULT 0")
            if "invalid_attempt_count" not in columns:
                conn.execute("ALTER TABLE conversations ADD COLUMN invalid_attempt_count INTEGER NOT NULL DEFAULT 0")
            if "escalation_reason" not in columns:
                conn.execute("ALTER TABLE conversations ADD COLUMN escalation_reason TEXT")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    content TEXT NOT NULL,
                    status TEXT NOT NULL,
                    provider_message_id TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (conversation_id)
                        REFERENCES conversations(conversation_id)
                        ON DELETE CASCADE
                )
            """)

            msg_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(messages)").fetchall()
            }
            if "provider_message_id" not in msg_columns:
                conn.execute(
                    "ALTER TABLE messages ADD COLUMN provider_message_id TEXT"
                )

            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_conversation
                ON messages(conversation_id, created_at)
            """)

            conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_provider_id
                ON messages(provider_message_id)
                WHERE provider_message_id IS NOT NULL
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS webhook_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    processed_at TEXT NOT NULL
                )
            """)

    def create_conversation(self, conversation: Conversation, conn=None):
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                if session.get(NDRRecord, conversation.ndr_id) is None:
                    session.add(
                        NDRRecord(
                            ndr_id=conversation.ndr_id,
                            awb=conversation.awb,
                            reason_code=conversation.reason_code,
                            normalized_reason=conversation.normalized_reason,
                            customer_id=conversation.customer_id,
                            status="OPEN",
                        )
                    )
                    session.flush()
                rec = ConversationRecord(
                    conversation_id=conversation.conversation_id,
                    ndr_id=conversation.ndr_id,
                    awb=conversation.awb,
                    reason_code=conversation.reason_code,
                    normalized_reason=conversation.normalized_reason,
                    language=conversation.language,
                    status=conversation.status.value,
                    collected_data=conversation.collected_data,
                    customer_id=conversation.customer_id,
                    reminder_count=conversation.reminder_count,
                    invalid_attempt_count=conversation.invalid_attempt_count,
                    escalation_reason=conversation.escalation_reason,
                    created_at=conversation.created_at,
                    updated_at=conversation.updated_at,
                )
                session.add(rec)
                try:
                    session.flush()
                except IntegrityError as exc:
                    raise ValueError("Conversation or NDR already exists") from exc
                return conversation

        if conn is not None:
            return self._create_conversation(conn, conversation)
        with self._connect(immediate=True) as tx_conn:
            return self._create_conversation(tx_conn, conversation)

    def _create_conversation(self, conn, conversation: Conversation):
        try:
            conn.execute("""
                INSERT INTO conversations (
                    conversation_id, ndr_id, awb,
                    reason_code, normalized_reason,
                    language, status, collected_data,
                    customer_id, reminder_count, invalid_attempt_count,
                    escalation_reason, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                conversation.conversation_id,
                conversation.ndr_id,
                conversation.awb,
                conversation.reason_code,
                conversation.normalized_reason,
                conversation.language,
                conversation.status.value,
                json.dumps(conversation.collected_data),
                conversation.customer_id,
                conversation.reminder_count,
                conversation.invalid_attempt_count,
                conversation.escalation_reason,
                conversation.created_at.isoformat(),
                conversation.updated_at.isoformat()
            ))
        except sqlite3.IntegrityError as exc:
            raise ValueError("Conversation or NDR already exists") from exc

        return conversation

    def get_conversation(self, conversation_id: str, conn=None):
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                rec = session.get(ConversationRecord, conversation_id)
                return self._sa_to_conversation(rec) if rec else None

        if conn is not None:
            row = conn.execute("""
                SELECT * FROM conversations
                WHERE conversation_id = ?
            """, (conversation_id,)).fetchone()
        else:
            with self._connect() as tx_conn:
                row = tx_conn.execute("""
                    SELECT * FROM conversations
                    WHERE conversation_id = ?
                """, (conversation_id,)).fetchone()

        if row is None:
            return None

        return self._row_to_conversation(row)

    def get_by_ndr_id(self, ndr_id: str, conn=None):
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                stmt = select(ConversationRecord).where(ConversationRecord.ndr_id == ndr_id)
                if conn is not None and session.bind and session.bind.dialect.name == "postgresql":
                    stmt = stmt.with_for_update()
                rec = session.execute(stmt).scalar_one_or_none()
                return self._sa_to_conversation(rec) if rec else None

        if conn is not None:
            row = conn.execute("""
                SELECT * FROM conversations
                WHERE ndr_id = ?
            """, (ndr_id,)).fetchone()
        else:
            with self._connect() as tx_conn:
                row = tx_conn.execute("""
                    SELECT * FROM conversations
                    WHERE ndr_id = ?
                """, (ndr_id,)).fetchone()

        if row is None:
            return None

        return self._row_to_conversation(row)

    def update_conversation(self, conversation: Conversation, conn=None):
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                rec = session.get(ConversationRecord, conversation.conversation_id)
                if rec is None:
                    raise ValueError("Conversation not found")
                validate_transition(ConversationStatus(rec.status), conversation.status)
                conversation.updated_at = datetime.now(timezone.utc)
                rec.reason_code = conversation.reason_code
                rec.normalized_reason = conversation.normalized_reason
                rec.language = conversation.language
                rec.status = conversation.status.value
                rec.collected_data = dict(conversation.collected_data)
                rec.customer_id = conversation.customer_id
                rec.reminder_count = conversation.reminder_count
                rec.invalid_attempt_count = conversation.invalid_attempt_count
                rec.escalation_reason = conversation.escalation_reason
                rec.updated_at = conversation.updated_at
                session.flush()
                return conversation

        if conn is not None:
            return self._update_conversation(conn, conversation)
        with self._connect(immediate=True) as tx_conn:
            return self._update_conversation(tx_conn, conversation)

    def _update_conversation(self, conn, conversation: Conversation):
        existing_row = conn.execute(
            "SELECT status FROM conversations WHERE conversation_id = ?",
            (conversation.conversation_id,),
        ).fetchone()

        if existing_row is None:
            raise ValueError("Conversation not found")

        current_status = ConversationStatus(existing_row["status"])
        validate_transition(current_status, conversation.status)

        conversation.updated_at = datetime.now(timezone.utc)

        conn.execute("""
            UPDATE conversations
            SET reason_code = ?,
                normalized_reason = ?,
                language = ?,
                status = ?,
                collected_data = ?,
                customer_id = ?,
                reminder_count = ?,
                invalid_attempt_count = ?,
                escalation_reason = ?,
                updated_at = ?
            WHERE conversation_id = ?
        """, (
            conversation.reason_code,
            conversation.normalized_reason,
            conversation.language,
            conversation.status.value,
            json.dumps(conversation.collected_data),
            conversation.customer_id,
            conversation.reminder_count,
            conversation.invalid_attempt_count,
            conversation.escalation_reason,
            conversation.updated_at.isoformat(),
            conversation.conversation_id
        ))

        return conversation

    def add_message(self, message: Message, conn=None):
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                session.add(
                    MessageRecord(
                        message_id=message.message_id,
                        conversation_id=message.conversation_id,
                        direction=message.direction.value,
                        content=message.content,
                        status=message.status.value,
                        provider_message_id=message.provider_message_id,
                        created_at=message.created_at,
                    )
                )
                session.flush()
                return message

        if conn is not None:
            return self._add_message(conn, message)
        with self._connect(immediate=True) as tx_conn:
            return self._add_message(tx_conn, message)

    @staticmethod
    def _add_message(conn, message: Message):
        conn.execute("""
            INSERT INTO messages (
                message_id, conversation_id,
                direction, content, status, provider_message_id, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            message.message_id,
            message.conversation_id,
            message.direction.value,
            message.content,
            message.status.value,
            message.provider_message_id,
            message.created_at.isoformat()
        ))

        return message

    def update_message_status(
        self,
        message_id: str,
        status: MessageStatus,
        provider_message_id: str = None,
        conn=None,
    ):
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                rec = session.get(MessageRecord, message_id)
                if rec is None:
                    raise ValueError("Message not found")
                validate_message_transition(MessageStatus(rec.status), status)
                rec.status = status.value
                if provider_message_id:
                    rec.provider_message_id = provider_message_id
                session.flush()
                return self._sa_to_message(rec)

        if conn is not None:
            return self._update_message_status(
                conn, message_id, status, provider_message_id
            )
        with self._connect(immediate=True) as tx_conn:
            return self._update_message_status(
                tx_conn, message_id, status, provider_message_id
            )

    def _update_message_status(self, conn, message_id, status, provider_message_id):
        row = conn.execute(
            "SELECT * FROM messages WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Message not found")

        current_status = MessageStatus(row["status"])
        validate_message_transition(current_status, status)

        new_provider_id = provider_message_id or row["provider_message_id"]
        conn.execute(
            """
            UPDATE messages
            SET status = ?, provider_message_id = ?
            WHERE message_id = ?
            """,
            (status.value, new_provider_id, message_id),
        )
        updated = conn.execute(
            "SELECT * FROM messages WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return self._row_to_message(updated)

    def update_message_status_by_provider_id(
        self,
        provider_message_id: str,
        status: MessageStatus,
        conn=None,
    ):
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                rec = session.execute(
                    select(MessageRecord).where(
                        MessageRecord.provider_message_id == provider_message_id
                    )
                ).scalar_one_or_none()
                if rec is None:
                    return None
                validate_message_transition(MessageStatus(rec.status), status)
                rec.status = status.value
                session.flush()
                return self._sa_to_message(rec)

        if conn is not None:
            return self._update_message_status_by_provider_id(
                conn, provider_message_id, status
            )
        with self._connect(immediate=True) as tx_conn:
            return self._update_message_status_by_provider_id(
                tx_conn, provider_message_id, status
            )

    def _update_message_status_by_provider_id(
        self, conn, provider_message_id, status
    ):
        row = conn.execute(
            "SELECT * FROM messages WHERE provider_message_id = ?",
            (provider_message_id,),
        ).fetchone()
        if row is None:
            return None

        current_status = MessageStatus(row["status"])
        validate_message_transition(current_status, status)

        conn.execute(
            "UPDATE messages SET status = ? WHERE message_id = ?",
            (status.value, row["message_id"]),
        )
        updated = conn.execute(
            "SELECT * FROM messages WHERE message_id = ?",
            (row["message_id"],),
        ).fetchone()
        return self._row_to_message(updated)

    def get_active_by_customer_id(self, customer_id: str, conn=None):
        """Return the most recently updated active conversation for a customer_id."""
        active_statuses = (
            ConversationStatus.WAITING_FOR_CUSTOMER.value,
            ConversationStatus.COLLECTING_INFORMATION.value,
            ConversationStatus.INITIATED.value,
        )
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                rec = session.execute(
                    select(ConversationRecord)
                    .where(
                        ConversationRecord.customer_id == customer_id,
                        ConversationRecord.status.in_(active_statuses),
                    )
                    .order_by(ConversationRecord.updated_at.desc())
                    .limit(1)
                ).scalar_one_or_none()
                return self._sa_to_conversation(rec) if rec else None

        query = """
            SELECT * FROM conversations
            WHERE customer_id = ? AND status IN (?, ?, ?)
            ORDER BY updated_at DESC
            LIMIT 1
        """
        params = (customer_id, *active_statuses)
        if conn is not None:
            row = conn.execute(query, params).fetchone()
        else:
            with self._connect() as tx_conn:
                row = tx_conn.execute(query, params).fetchone()
        if row is None:
            return None
        return self._row_to_conversation(row)

    def record_webhook_event(self, event_id: str, event_type: str, conn=None) -> bool:
        """Record a webhook event ID idempotently; returns True if new, False if duplicate."""
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                if session.get(WebhookEventRecord, event_id) is not None:
                    return False
                session.add(
                    WebhookEventRecord(
                        event_id=event_id,
                        event_type=event_type,
                        processed_at=datetime.now(timezone.utc),
                    )
                )
                try:
                    session.flush()
                    return True
                except IntegrityError:
                    session.rollback()
                    return False

        if conn is not None:
            return self._record_webhook_event(conn, event_id, event_type)
        with self._connect(immediate=True) as tx_conn:
            return self._record_webhook_event(tx_conn, event_id, event_type)

    @staticmethod
    def _record_webhook_event(conn, event_id: str, event_type: str) -> bool:
        cursor = conn.execute(
            """
            INSERT INTO webhook_events (event_id, event_type, processed_at)
            VALUES (?, ?, ?)
            ON CONFLICT(event_id) DO NOTHING
            """,
            (event_id, event_type, datetime.now(timezone.utc).isoformat()),
        )
        return cursor.rowcount == 1

    def get_messages(self, conversation_id: str, conn=None):
        if self.session_factory is not None:
            with self._sa_session(conn) as session:
                recs = session.execute(
                    select(MessageRecord)
                    .where(MessageRecord.conversation_id == conversation_id)
                    .order_by(MessageRecord.created_at.asc(), MessageRecord.message_id.asc())
                ).scalars()
                return [self._sa_to_message(r) for r in recs]

        if conn is not None:
            rows = conn.execute("""
                SELECT * FROM messages
                WHERE conversation_id = ?
                ORDER BY created_at ASC, message_id ASC
            """, (conversation_id,)).fetchall()
        else:
            with self._connect() as tx_conn:
                rows = tx_conn.execute("""
                    SELECT * FROM messages
                    WHERE conversation_id = ?
                    ORDER BY created_at ASC, message_id ASC
                """, (conversation_id,)).fetchall()

        return [self._row_to_message(row) for row in rows]

    def get_stale_waiting_conversations(self, cutoff_iso: str, conn=None):
        if self.session_factory is not None:
            cutoff_dt = datetime.fromisoformat(cutoff_iso)
            with self._sa_session(conn) as session:
                recs = session.execute(
                    select(ConversationRecord)
                    .where(
                        ConversationRecord.status == ConversationStatus.WAITING_FOR_CUSTOMER.value,
                        ConversationRecord.updated_at < cutoff_dt,
                    )
                    .order_by(ConversationRecord.updated_at.asc())
                ).scalars()
                return [self._sa_to_conversation(r) for r in recs]

        query = """
            SELECT * FROM conversations
            WHERE status = ? AND updated_at < ?
            ORDER BY updated_at ASC
        """
        params = (ConversationStatus.WAITING_FOR_CUSTOMER.value, cutoff_iso)
        if conn is not None:
            rows = conn.execute(query, params).fetchall()
        else:
            with self._connect() as tx_conn:
                rows = tx_conn.execute(query, params).fetchall()
        return [self._row_to_conversation(row) for row in rows]

    @staticmethod
    def _sa_to_conversation(rec: ConversationRecord) -> Conversation:
        return Conversation(
            awb=rec.awb,
            ndr_id=rec.ndr_id,
            reason_code=rec.reason_code,
            normalized_reason=rec.normalized_reason,
            language=rec.language,
            status=ConversationStatus(rec.status),
            collected_data=dict(rec.collected_data or {}),
            customer_id=rec.customer_id,
            reminder_count=rec.reminder_count,
            invalid_attempt_count=rec.invalid_attempt_count,
            escalation_reason=rec.escalation_reason,
            conversation_id=rec.conversation_id,
            created_at=rec.created_at,
            updated_at=rec.updated_at,
        )

    @staticmethod
    def _sa_to_message(rec: MessageRecord) -> Message:
        return Message(
            conversation_id=rec.conversation_id,
            direction=MessageDirection(rec.direction),
            content=rec.content,
            status=MessageStatus(rec.status),
            provider_message_id=rec.provider_message_id,
            message_id=rec.message_id,
            created_at=rec.created_at,
        )

    @staticmethod
    def _row_to_conversation(row):
        return Conversation(
            awb=row["awb"],
            ndr_id=row["ndr_id"],
            reason_code=row["reason_code"],
            normalized_reason=row["normalized_reason"],
            language=row["language"],
            status=ConversationStatus(row["status"]),
            collected_data=json.loads(row["collected_data"]),
            customer_id=row["customer_id"],
            reminder_count=row["reminder_count"],
            invalid_attempt_count=row["invalid_attempt_count"],
            escalation_reason=row["escalation_reason"],
            conversation_id=row["conversation_id"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"])
        )

    @staticmethod
    def _row_to_message(row):
        return Message(
            conversation_id=row["conversation_id"],
            direction=MessageDirection(row["direction"]),
            content=row["content"],
            status=MessageStatus(row["status"]),
            provider_message_id=row["provider_message_id"],
            message_id=row["message_id"],
            created_at=datetime.fromisoformat(row["created_at"])
        )
