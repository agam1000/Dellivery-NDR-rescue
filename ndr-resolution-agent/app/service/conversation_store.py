import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager
from app.models.conversation import Conversation, ConversationStatus
from app.models.message import Message, MessageDirection, MessageStatus


class ConversationStore:

    def __init__(self, db_path="data/conversations.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_database()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")

        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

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
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    content TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (conversation_id)
                        REFERENCES conversations(conversation_id)
                        ON DELETE CASCADE
                )
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_conversation
                ON messages(conversation_id, created_at)
            """)

    def create_conversation(self, conversation: Conversation):
        try:
            with self._connect() as conn:
                conn.execute("""
                    INSERT INTO conversations (
                        conversation_id, ndr_id, awb,
                        reason_code, normalized_reason,
                        language, status, collected_data,
                        created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    conversation.conversation_id,
                    conversation.ndr_id,
                    conversation.awb,
                    conversation.reason_code,
                    conversation.normalized_reason,
                    conversation.language,
                    conversation.status.value,
                    json.dumps(conversation.collected_data),
                    conversation.created_at.isoformat(),
                    conversation.updated_at.isoformat()
                ))
        except sqlite3.IntegrityError as exc:
            raise ValueError("Conversation or NDR already exists") from exc

        return conversation

    def get_conversation(self, conversation_id: str):
        with self._connect() as conn:
            row = conn.execute("""
                SELECT * FROM conversations
                WHERE conversation_id = ?
            """, (conversation_id,)).fetchone()

        if row is None:
            return None

        return self._row_to_conversation(row)

    def get_by_ndr_id(self, ndr_id: str):
        with self._connect() as conn:
            row = conn.execute("""
                SELECT * FROM conversations
                WHERE ndr_id = ?
            """, (ndr_id,)).fetchone()

        if row is None:
            return None

        return self._row_to_conversation(row)

    def update_conversation(self, conversation: Conversation):
        conversation.updated_at = datetime.now(timezone.utc)

        with self._connect() as conn:
            cursor = conn.execute("""
                UPDATE conversations
                SET reason_code = ?,
                    normalized_reason = ?,
                    language = ?,
                    status = ?,
                    collected_data = ?,
                    updated_at = ?
                WHERE conversation_id = ?
            """, (
                conversation.reason_code,
                conversation.normalized_reason,
                conversation.language,
                conversation.status.value,
                json.dumps(conversation.collected_data),
                conversation.updated_at.isoformat(),
                conversation.conversation_id
            ))

        if cursor.rowcount == 0:
            raise ValueError("Conversation not found")

        return conversation

    def add_message(self, message: Message):
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO messages (
                    message_id, conversation_id,
                    direction, content, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                message.message_id,
                message.conversation_id,
                message.direction.value,
                message.content,
                message.status.value,
                message.created_at.isoformat()
            ))

        return message

    def get_messages(self, conversation_id: str):
        with self._connect() as conn:
            rows = conn.execute("""
                SELECT * FROM messages
                WHERE conversation_id = ?
                ORDER BY created_at ASC, message_id ASC
            """, (conversation_id,)).fetchall()

        return [self._row_to_message(row) for row in rows]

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
            message_id=row["message_id"],
            created_at=datetime.fromisoformat(row["created_at"])
        )
