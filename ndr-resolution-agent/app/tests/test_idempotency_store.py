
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
