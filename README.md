# NDR Resolution Agent

An AI-powered Non-Delivery Report (NDR) Resolution Agent that helps e-commerce brands automatically resolve failed delivery attempts, reduce Return-to-Origin (RTO) rates, and execute safe, idempotent updates to a Transportation Management System (TMS).

## Repository Structure

- `ndr-resolution-agent/` — FastAPI application, conversation engine, TMS client, persistence layer, ops dashboard, evaluation harness, and test suite.
- `client_brief.md` — Pilot requirements, business constraints, and success criteria.
- `kickoff_transcript.md` — Kick-off call notes covering TMS behavior, customer languages, and ops workflows.
- `ndr_events.jsonl` — 2,000 sample NDR events matching the TMS sandbox feed.
- `sample_conversations.jsonl` — 300 multilingual customer conversations (English, Hindi, Hinglish, Tamil) with gold outcomes for evaluation.

## Architecture

```
NDR Ingestion (POST /api/ndrs/ingest)
    ↓
NDR Classification (app/service/reason_mapper.py)
    ↓
Conversation Engine (app/service/conversation_engine.py)
    ↓
Messaging Adapter (MockMessagingAdapter / WhatsAppBusinessAdapter)
    ↓
Customer Response / Webhook (POST /api/webhooks/messaging)
    ↓
LLM Intent Extraction + Deterministic Fallback (app/service/intent_extractor.py)
    ↓
Deterministic Validation (app/service/information_collector.py)
    ↓
Resolution Decision & Brand Policy Validation (app/service/resolution_service.py, brand_config.py)
    ↓
Safe TMS Execution with Idempotency (app/service/tms_client.py)
    ↓
PostgreSQL / SQLAlchemy Persistence & Event Timeline (app/db/)
    ↓
Operations Dashboard (/dashboard) & REST API (/api/*)
```

## Key Features

- **NDR Classification & Multilingual Conversations:** Handles `CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `CUSTOMER_REFUSED`, and `COD_NOT_READY` across English, Hindi, Hinglish, and Tamil.
- **LLM + Deterministic Guardrails:** Provider-independent `LLMClient` (`OpenAICompatibleLLMClient` / `MockLLMClient`) with automatic deterministic fallback, PII masking (`pii_masker.py`), prompt-injection detection, no-discount/no-refund enforcement, and deterministic date/slot/pincode validation.
- **Safe TMS Write-Back:** Rate-limited (`RateLimiter`), idempotent (`IdempotencyStore`) TMS writes with pre-write pincode serviceability checks and automatic escalation on `UNCERTAIN` outcomes (no blind retries).
- **Compliance & Security:** HMAC-SHA256 customer identification (`OPT_OUT_SECRET.txt`), persistent `STOP` suppression across NDRs, `X-Hub-Signature-256` webhook verification, role-based API auth (`viewer`, `operator`, `admin`), and audit logging.
- **Brand Configuration:** Isolated per-brand `BrandPolicy` settings (tone, languages, permitted actions, COD-to-prepaid, address update, and reattempt rules).
- **Operations Dashboard:** Built-in UI at `/dashboard` for monitoring KPIs, searching/filtering NDRs, inspecting conversation histories and event timelines, and performing manual escalation, safe retries, or closures.

## Quick Start (Local Development)

```bash
cd ndr-resolution-agent
pip install -r requirements.txt
cp .env.example .env
python3 -c "import os; print(os.urandom(32).hex())" > app/OPT_OUT_SECRET.txt
uvicorn app.main:app --reload
```

- **Operations Dashboard:** `http://localhost:8000/dashboard`
- **Swagger / OpenAPI Docs:** `http://localhost:8000/docs`
- **Health Check:** `http://localhost:8000/health`

## Docker Compose & PostgreSQL

```bash
cd ndr-resolution-agent
cp .env.example .env
docker compose up --build
```

PostgreSQL 16 automatically runs `ndr-resolution-agent/migrations/001_initial_schema.sql` on initialization.

## Testing & Evaluation

Run the unit and integration test suite (excluding live external TMS sandbox calls):

```bash
cd ndr-resolution-agent
pytest -v -k "not (test_get_ndrs and not retries) and not test_get_shipment and not test_get_all_ndrs"
```

Run the G1 evaluation harness across all 300 `sample_conversations.jsonl` cases:

```bash
cd ndr-resolution-agent
PYTHONPATH=. python3 -m app.eval.run_eval
```

## Known Limitations

- The TMS sandbox has no idempotency-key reconciliation endpoint; `UNCERTAIN` writes are escalated to ops (`409 Conflict` on automated retry) rather than blindly retried.
- Without `LLM_API_KEY`, intent extraction uses the deterministic multilingual fallback (`EN`/`HI`/`Hinglish`/`TA`).
- Without `DATABASE_URL`, SQLAlchemy defaults to `sqlite:///data/ndr_app.db`.
