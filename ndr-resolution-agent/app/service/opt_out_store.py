import hashlib
import hmac
import sqlite3
from contextlib import contextmanager
from pathlib import Path
import phonenumbers

class OptOutStore:

    def __init__(
        self,
        secret_path="app/OPT_OUT_SECRET.txt",
        db_path="data/opt_outs.db"
    ):
        self.secret_path = Path(secret_path)
        self.db_path = Path(db_path)

        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        if not self.secret_path.exists():
            raise FileNotFoundError("Opt-out secret file not found")

        secret = self.secret_path.read_text().strip()

        try:
            secret_bytes = bytes.fromhex(secret)
        except ValueError as exc:
            raise ValueError("Opt-out secret must be valid hexadecimal") from exc

        if len(secret_bytes) != 32:
            raise ValueError("Opt-out secret must be exactly 32 bytes")

        self.secret = secret_bytes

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

        with self._connect() as conn:
            conn.execute("""
                INSERT INTO opt_outs (customer_id, opted_out_at)
                VALUES (?, datetime('now'))
                ON CONFLICT(customer_id) DO NOTHING
            """, (customer_id,))

        return True

    def is_opted_out(self, phone):
        customer_id = self._customer_id(phone)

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
