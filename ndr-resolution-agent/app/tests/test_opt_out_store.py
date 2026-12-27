import sqlite3
import pytest
from app.service.opt_out_store import OptOutStore


@pytest.fixture
def store(tmp_path):
    secret_path = tmp_path / "secret.txt"
    secret_path.write_text("a" * 64)

    db_path = tmp_path / "opt_outs.db"

    return OptOutStore(
        secret_path=secret_path,
        db_path=db_path
    )


def test_customer_can_opt_out(store):
    phone = "+919876543210"

    store.opt_out(phone)

    assert store.is_opted_out(phone) is True


def test_customer_not_opted_out_initially(store):
    assert store.is_opted_out("+919876543210") is False


def test_duplicate_opt_out_does_not_create_duplicate_records(store):
    phone = "+919876543210"

    store.opt_out(phone)
    store.opt_out(phone)

    with sqlite3.connect(store.db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM opt_outs"
        ).fetchone()[0]

    assert count == 1


def test_opt_out_persists_after_restart(store):
    phone = "+919876543210"

    store.opt_out(phone)

    restarted_store = OptOutStore(
        secret_path=store.secret_path,
        db_path=store.db_path
    )

    assert restarted_store.is_opted_out(phone) is True


def test_raw_phone_number_is_not_stored(store):
    phone = "+919876543210"

    store.opt_out(phone)

    database_content = store.db_path.read_bytes()

    assert phone.encode() not in database_content


def test_different_customers_have_independent_opt_outs(store):
    opted_out_phone = "+919876543210"
    other_phone = "+919876543211"

    store.opt_out(opted_out_phone)

    assert store.is_opted_out(opted_out_phone) is True
    assert store.is_opted_out(other_phone) is False


@pytest.mark.parametrize("phone", ["", "   ", None, 12345])
def test_invalid_phone_is_rejected(store, phone):
    with pytest.raises(ValueError):
        store.opt_out(phone)


def test_invalid_phone_is_rejected_during_lookup(store):
    with pytest.raises(ValueError):
        store.is_opted_out("")


def test_indian_phone_formats_produce_same_customer_id(store):
    first = store._customer_id("+919876543210")
    second = store._customer_id("9876543210")
    third = store._customer_id("+91 98765 43210")

    assert first == second == third


def test_invalid_phone_is_rejected(store):
    with pytest.raises(ValueError):
        store.opt_out("123")


def test_invalid_country_code_is_rejected(store):
    with pytest.raises(ValueError):
        store.opt_out("+999123456789")