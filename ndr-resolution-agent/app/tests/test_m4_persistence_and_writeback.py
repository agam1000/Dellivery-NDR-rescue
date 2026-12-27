import os
from unittest.mock import Mock
import httpx
import pytest

from app.db.repository import NDRRepository
from app.db.session import get_engine, get_session_factory, init_db
from app.models.conversation import ConversationStatus
from app.service.conversation_engine import ConversationEngine
from app.service.conversation_store import ConversationStore
from app.service.idempotency_store import IdempotencyStore
from app.service.messaging_adapter import MockMessagingAdapter
from app.service.opt_out_service import OptOutService
from app.service.opt_out_store import OptOutStore
from app.service.outbound_messaging import OutboundMessagingService
from app.service.resolution_service import ResolutionService
from app.service.tms_client import TMSClient


@pytest.fixture
def m4_env(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'app.db'}")
    init_db(engine)
    repo = NDRRepository(get_session_factory(engine))

    secret_file = tmp_path / "secret.txt"
    secret_file.write_text(os.urandom(32).hex())
    conv_store = ConversationStore(tmp_path / "conversations.db")
    opt_out_store = OptOutStore(
        secret_path=secret_file,
        db_path=tmp_path / "opt_outs.db",
    )
    opt_out_service = OptOutService(store=opt_out_store)
    adapter = MockMessagingAdapter()
    messaging = OutboundMessagingService(opt_out_service=opt_out_service, adapter=adapter)
    conv_engine = ConversationEngine(
        store=conv_store,
        messaging_service=messaging,
        opt_out_service=opt_out_service,
    )

    tms = TMSClient("https://tms.example.test", "test-key")
    tms.idempotency_store = IdempotencyStore(db_path=tmp_path / "idempotency.db")

    resolution = ResolutionService(
        repository=repo,
        conversation_store=conv_store,
        tms_client=tms,
    )
    return repo, conv_engine, conv_store, opt_out_service, tms, resolution


def _ndr(ndr_id="NDR-M4-1", awb="AWB-M4-1", reason="CUSTOMER_NOT_REACHABLE", brand="Bewakoof"):
    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": brand,
        "reason_code": reason,
        "payment_mode": "COD",
        "cod_amount": 599,
        "attempt_no": 1,
        "customer": {
            "name": "Ravi Kumar",
            "phone": "+919876543210",
            "preferred_language": "en",
        },
        "address": {
            "line1": "123 Secret Street",
            "city": "Bengaluru",
            "pincode": "560038",
        },
    }


def test_ingest_ndr_is_idempotent_and_strips_pii(m4_env):
    repo, _, _, opt_out_service, _, _ = m4_env
    ndr = _ndr()
    cid = opt_out_service.get_customer_id(ndr["customer"]["phone"])

    rec1, created1 = repo.ingest_ndr(ndr, customer_id=cid)
    rec2, created2 = repo.ingest_ndr(ndr, customer_id=cid)

    assert created1 is True
    assert created2 is False
    assert rec1.ndr_id == rec2.ndr_id
    assert rec1.customer_id == cid
    # Raw phone and street address must NOT be stored in raw_payload_sanitized
    dumped = str(rec1.raw_payload_sanitized)
    assert "9876543210" not in dumped
    assert "123 Secret Street" not in dumped
    assert "Ravi Kumar" not in dumped


def test_duplicate_safe_event_ingestion(m4_env):
    repo, _, _, _, _, _ = m4_env
    repo.ingest_ndr(_ndr())

    first = repo.record_event("NDR-M4-1", "custom_evt", idempotency_key="evt-unique-1")
    second = repo.record_event("NDR-M4-1", "custom_evt", idempotency_key="evt-unique-1")
    assert first is True
    assert second is False


def test_end_to_end_reattempt_writeback_and_duplicate_prevention(m4_env, monkeypatch):
    repo, conv_engine, conv_store, opt_out_service, tms, resolution = m4_env
    ndr = _ndr()
    repo.ingest_ndr(ndr, customer_id=opt_out_service.get_customer_id(ndr["customer"]["phone"]))
    conv_engine.start_conversation(ndr)
    conv_engine.process_customer_response("NDR-M4-1", "+919876543210", "Tomorrow morning")

    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.content = b'{"ok": true}'
    mock_resp.json.return_value = {"ok": True, "scheduled": True}
    mock_resp.raise_for_status.return_value = None
    req_mock = Mock(return_value=mock_resp)
    monkeypatch.setattr(tms.client, "request", req_mock)

    result = resolution.resolve("NDR-M4-1")
    assert result["status"] == "RESOLVED"
    assert result["action"] == "reattempt"
    assert req_mock.call_count == 1

    assert repo.get_ndr("NDR-M4-1").status == "RESOLVED"
    assert conv_store.get_by_ndr_id("NDR-M4-1").status == ConversationStatus.COMPLETED

    op = repo.get_tms_operation("NDR-M4-1:reattempt")
    assert op is not None
    assert op.status == "CONFIRMED"

    events = repo.get_events("NDR-M4-1")
    event_types = [e.event_type for e in events]
    assert "ndr_ingested" in event_types
    assert "decision_recorded" in event_types
    assert "tms_write_confirmed" in event_types

    # Duplicate resolution must NOT re-execute TMS write
    conv_before = conv_store.get_by_ndr_id("NDR-M4-1")
    assert conv_before.status == ConversationStatus.COMPLETED
    with pytest.raises(ValueError, match="not READY_FOR_VALIDATION"):
        resolution.resolve("NDR-M4-1")
    assert req_mock.call_count == 1


def test_unserviceable_pincode_blocks_address_write_and_escalates(m4_env, monkeypatch):
    repo, conv_engine, conv_store, opt_out_service, tms, resolution = m4_env
    ndr = _ndr(ndr_id="NDR-ADDR-1", awb="AWB-ADDR-1", reason="ADDRESS_ISSUE")
    repo.ingest_ndr(ndr, customer_id=opt_out_service.get_customer_id(ndr["customer"]["phone"]))
    conv_engine.start_conversation(ndr)
    conv_engine.process_customer_response(
        "NDR-ADDR-1",
        "+919876543210",
        "Flat 101, MG Road, near Metro, pincode 999999",
    )

    monkeypatch.setattr(tms, "check_pincode", Mock(return_value={"serviceable": False}))
    write_spy = Mock()
    monkeypatch.setattr(tms, "update_address", write_spy)

    result = resolution.resolve("NDR-ADDR-1")
    assert result["status"] == "ESCALATED"
    assert "not serviceable" in result["errors"][0]
    assert write_spy.call_count == 0
    assert repo.get_ndr("NDR-ADDR-1").status == "ESCALATED"
    assert conv_store.get_by_ndr_id("NDR-ADDR-1").status == ConversationStatus.NEEDS_REVIEW


def test_uncertain_tms_write_escalates_and_does_not_retry(m4_env, monkeypatch):
    repo, conv_engine, conv_store, opt_out_service, tms, resolution = m4_env
    ndr = _ndr(ndr_id="NDR-UNC-1", awb="AWB-UNC-1")
    repo.ingest_ndr(ndr, customer_id=opt_out_service.get_customer_id(ndr["customer"]["phone"]))
    conv_engine.start_conversation(ndr)
    conv_engine.process_customer_response("NDR-UNC-1", "+919876543210", "Tomorrow evening")

    req_mock = Mock(side_effect=httpx.TimeoutException("read timeout"))
    monkeypatch.setattr(tms.client, "request", req_mock)

    result = resolution.resolve("NDR-UNC-1")
    assert result["status"] == "UNCERTAIN"
    assert req_mock.call_count == 1
    assert repo.get_tms_operation("NDR-UNC-1:reattempt").status == "UNCERTAIN"
    assert repo.get_ndr("NDR-UNC-1").status == "ESCALATED"
    assert conv_store.get_by_ndr_id("NDR-UNC-1").status == ConversationStatus.NEEDS_REVIEW

    metrics = repo.get_overview_metrics()
    assert metrics["uncertain_writes"] == 1
    assert metrics["escalated"] == 1


def test_list_ndrs_search_and_filters(m4_env):
    repo, _, _, _, _, _ = m4_env
    repo.ingest_ndr(_ndr(ndr_id="NDR-1", awb="AWB-111", brand="Plum", reason="COD_NOT_READY"))
    repo.ingest_ndr(_ndr(ndr_id="NDR-2", awb="AWB-222", brand="boAt", reason="ADDRESS_ISSUE"))

    assert len(repo.list_ndrs(search="AWB-111")) == 1
    assert len(repo.list_ndrs(brand="boAt")) == 1
    assert len(repo.list_ndrs(reason="PAYMENT_READINESS")) == 1
