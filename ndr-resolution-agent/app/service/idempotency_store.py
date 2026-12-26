import sqlite3
import uuid
from pathlib import Path


class IdempotencyStore:

    def __init__(self, db_path="data/idempotency.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        with sqlite3.connect(self.db_path) as conn:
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

    def prepare(self, operation_id: str, action: str):
        with sqlite3.connect(self.db_path) as conn:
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
                    raise ValueError("Operation ID already used for another action")

                return {
                    "operation_id": existing[0],
                    "action": existing[1],
                    "idempotency_key": existing[2],
                    "status": existing[3],
                    "is_new": False
                }

            key = str(uuid.uuid4())

            conn.execute(
                """
                INSERT INTO operations
                (operation_id, action, idempotency_key, status)
                VALUES (?, ?, ?, 'PENDING')
                """,
                (operation_id, action, key)
            )

            return {
                "operation_id": operation_id,
                "action": action,
                "idempotency_key": key,
                "status": "PENDING",
                "is_new": True
            }

    def update_status(self, operation_id: str, status: str):
        allowed = {"PENDING", "CONFIRMED", "UNCERTAIN", "FAILED"}

        if status not in allowed:
            raise ValueError(f"Invalid operation status: {status}")

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                UPDATE operations
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE operation_id = ?
                """,
                (status, operation_id)
            )

    def get(self, operation_id: str):
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT operation_id, action, idempotency_key, status
                FROM operations
                WHERE operation_id = ?
                """,
                (operation_id,)
            ).fetchone()

        if row is None:
            return None

        return {
            "operation_id": row[0],
            "action": row[1],
            "idempotency_key": row[2],
            "status": row[3]
        }