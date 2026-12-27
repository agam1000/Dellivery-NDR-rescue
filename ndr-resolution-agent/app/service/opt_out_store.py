import hashlib
import hmac
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
import phonenumbers
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.db.models import OptOutRecord


class OptOutStore:

    def __init__(
        self,
        secret_path="app/OPT_OUT_SECRET.txt",
        db_path="data/opt_outs.db",
        secret: Optional[str] = None,
        session_factory: Optional[sessionmaker] = None,
    ):
        self.secret_path = Path(secret_path) if secret_path else None
        self.session_factory = session_factory
        self.db_path = Path(db_path)

        raw_secret = secret or os.getenv("OPT_OUT_SECRET")
        if not raw_secret:
            if not self.secret_path or not self.secret_path.exists():
                raise FileNotFoundError(
                    "Opt-out secret not found: set OPT_OUT_SECRET env var or provide secret_path"
                )
            raw_secret = self.secret_path.read_text().strip()
        else:
            raw_secret = raw_secret.strip()

        try:
            secret_bytes = bytes.fromhex(raw_secret)
        except ValueError as exc:
            raise ValueError("Opt-out secret must be valid hexadecimal") from exc

        if len(secret_bytes) != 32:
            raise ValueError("Opt-out secret must be exactly 32 bytes")

        self.secret = secret_bytes

        if self.session_factory is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._initialize_database()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row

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
                CREATE TABLE IF NOT EXISTS opt_outs (
                    customer_id TEXT PRIMARY KEY,
                    opted_out_at TEXT NOT NULL
                )
            """)

    def get_customer_id(self, phone):
        return self._customer_id(phone)

    def _customer_id(self, phone):
        normalized_phone = self._normalize_phone(phone)

        return hmac.new(
            self.secret,
            normalized_phone.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()

    def opt_out(self, phone):
        customer_id = self._customer_id(phone)

        if self.session_factory is not None:
            session = self.session_factory()
            try:
                existing = session.get(OptOutRecord, customer_id)
                if existing is None:
                    session.add(
                        OptOutRecord(
                            customer_id=customer_id,
                            opted_out_at=datetime.now(timezone.utc),
                        )
                    )
                    try:
                        session.commit()
                    except IntegrityError:
                        session.rollback()
                return True
            finally:
                session.close()

        with self._connect() as conn:
            conn.execute("""
                INSERT INTO opt_outs (customer_id, opted_out_at)
                VALUES (?, datetime('now'))
                ON CONFLICT(customer_id) DO NOTHING
            """, (customer_id,))

        return True

    def is_opted_out(self, phone):
        customer_id = self._customer_id(phone)

        if self.session_factory is not None:
            session = self.session_factory()
            try:
                return session.get(OptOutRecord, customer_id) is not None
            finally:
                session.close()

        with self._connect() as conn:
            row = conn.execute("""
                SELECT 1 FROM opt_outs
                WHERE customer_id = ?
            """, (customer_id,)).fetchone()

        return row is not None

    def _normalize_phone(self, phone):
        if not isinstance(phone, str) or not phone.strip():
            raise ValueError("Valid customer phone is required")

        try:
            parsed = phonenumbers.parse(phone.strip(), "IN")
        except phonenumbers.NumberParseException as exc:
            raise ValueError("Invalid phone number") from exc

        if not phonenumbers.is_valid_number(parsed):
            raise ValueError("Invalid phone number")

        return phonenumbers.format_number(
            parsed,
            phonenumbers.PhoneNumberFormat.E164
        )
