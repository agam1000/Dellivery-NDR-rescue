# NDR Resolution Agent

AI-powered Non-Delivery Report (NDR) Resolution Agent for e-commerce last-mile delivery rescue.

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

## Quick Start (Local Development)

1. Navigate to the application directory:
   ```bash
   cd ndr-resolution-agent
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and configure values (`OPS_*_KEY`, `TMS_API_KEY`, etc.).
3. Ensure `app/OPT_OUT_SECRET.txt` exists (32-byte hex secret, 64 hex characters):
   ```bash
   python3 -c "import os; print(os.urandom(32).hex())" > app/OPT_OUT_SECRET.txt
   ```
4. Start the API and Operations Dashboard:
   ```bash
   uvicorn app.main:app --reload
   ```
5. Open:
   - **Operations Dashboard:** http://localhost:8000/dashboard
   - **OpenAPI / Swagger Docs:** http://localhost:8000/docs
   - **Health Check:** http://localhost:8000/health

## Docker Compose & PostgreSQL Setup

```bash
cd ndr-resolution-agent
cp .env.example .env
docker compose up --build
```

PostgreSQL 16 automatically initializes the schema from `migrations/001_initial_schema.sql`.

## Key API Endpoints

| Method | Path | Role | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Health check |
| `GET` | `/dashboard` | UI | Operations Dashboard |
| `POST` | `/api/webhooks/messaging` | Webhook (`X-Hub-Signature-256`) | Inbound messages & delivery status callbacks |
| `POST` | `/api/ndrs/ingest` | `operator` | Ingest NDR & initiate customer conversation |
| `GET` | `/api/ndrs` | `viewer` | Search/filter NDRs (`search`, `status`, `brand`, `reason`) |
| `GET` | `/api/ndrs/{ndr_id}` | `viewer` | Full NDR detail, conversation, decisions, TMS ops, timeline |
| `POST` | `/api/conversations/{ndr_id}/messages` | `operator` | Ingest customer response |
| `POST` | `/api/ndrs/{ndr_id}/resolve` | `operator` | Validate & execute safe TMS write-back |
| `POST` | `/api/ndrs/{ndr_id}/escalate` | `operator` | Manual human escalation |
| `POST` | `/api/ndrs/{ndr_id}/intervene` | `operator` | Safe retry / manual resolution / close |
| `POST` | `/api/ndrs/{ndr_id}/close` | `operator` | Close NDR & conversation |
| `GET` | `/api/metrics` | `viewer` | Overview KPIs & LLM token usage |
| `GET` / `PUT` | `/api/brands/{brand}` | `viewer` / `admin` | Per-brand policy configuration |

## Testing

Run the full unit and integration test suite (excluding live external TMS sandbox calls):

```bash
cd ndr-resolution-agent
pytest -v -k "not (test_get_ndrs and not retries) and not test_get_shipment and not test_get_all_ndrs"
```

## Evaluation (G1)

Run the reproducible evaluation harness on `sample_conversations.jsonl` (300 multilingual cases):

```bash
cd ndr-resolution-agent
PYTHONPATH=. python3 -m app.eval.run_eval
```

## WhatsApp Business API Setup

1. Set `MESSAGING_PROVIDER=whatsapp`.
2. Set `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, and `WHATSAPP_VERIFY_TOKEN`.
3. Configure your Meta App webhook URL to `https://<your-host>/api/webhooks/messaging`.

## Known Limitations

- The TMS sandbox does not expose an idempotency-key reconciliation endpoint; `UNCERTAIN` writes are escalated to ops and never blindly retried.
- Without `LLM_API_KEY`, intent extraction uses the deterministic multilingual fallback (`EN`/`HI`/`Hinglish`/`TA`).
- In local environments without PostgreSQL, SQLAlchemy defaults to `sqlite:///data/ndr_app.db`.
