import sqlite3

from concurrent.futures import ThreadPoolExecutor
from app.service.idempotency_store import IdempotencyStore


def test_concurrent_prepare_allows_only_one_new_operation(tmp_path):

    db_path = tmp_path / "concurrent.db"

    store = IdempotencyStore(db_path)

    def prepare_operation():
        return store.prepare(
            "operation-concurrent-1",
            "schedule_reattempt"
        )

    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(
            executor.map(
                lambda _: prepare_operation(),
                range(5)
            )
        )

    new_operations = [
        result for result in results
        if result["is_new"]
    ]

    assert len(new_operations) == 1

    keys = {
        result["idempotency_key"]
        for result in results
    }

    assert len(keys) == 1

def test_stale_pending_operation_becomes_uncertain(tmp_path):
    db_path = tmp_path / "stale.db"
    store = IdempotencyStore(db_path)

    store.prepare("operation-old", "schedule_reattempt")

    # Simulate an operation abandoned 5 minutes ago.
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            UPDATE operations
            SET updated_at = datetime('now', '-5 minutes')
            WHERE operation_id = ?
            """,
            ("operation-old",)
        )

    recovered = store.mark_stale_pending_as_uncertain(
        stale_after_seconds=120
    )

    operation = store.get("operation-old")

    assert recovered == 1
    assert operation["status"] == "UNCERTAIN"


def test_recent_pending_operation_remains_pending(tmp_path):
    db_path = tmp_path / "recent.db"
    store = IdempotencyStore(db_path)

    store.prepare("operation-new", "schedule_reattempt")

    recovered = store.mark_stale_pending_as_uncertain(
        stale_after_seconds=120
    )

    operation = store.get("operation-new")

    assert recovered == 0
    assert operation["status"] == "PENDING"
