import os
from typing import Optional

from app.db.repository import NDRRepository
from app.db.session import get_engine, get_session_factory, init_db
from app.service.brand_config import BrandConfigStore
from app.service.conversation_engine import ConversationEngine
from app.service.conversation_store import ConversationStore
from app.service.idempotency_store import IdempotencyStore
from app.service.intent_extractor import IntentExtractorService
from app.service.llm_client import OpenAICompatibleLLMClient
from app.service.messaging_adapter import MockMessagingAdapter, WhatsAppBusinessAdapter
from app.service.opt_out_service import OptOutService
from app.service.opt_out_store import OptOutStore
from app.service.outbound_messaging import OutboundMessagingService
from app.service.resolution_service import ResolutionService
from app.service.tms_client import TMSClient


class AppContainer:
    """Dependency container wiring DB, M2 TMS, M3 Conversation, M4 Resolution, and G2 Brand Config."""

    def __init__(
        self,
        database_url: Optional[str] = None,
        conv_db_path: str = "data/conversations.db",
        opt_out_db_path: str = "data/opt_outs.db",
        opt_out_secret_path: str = "app/OPT_OUT_SECRET.txt",
        idempotency_db_path: str = "data/idempotency.db",
        tms_client: Optional[TMSClient] = None,
        adapter=None,
        use_sqlalchemy_stores: Optional[bool] = None,
    ):
        self.engine = get_engine(database_url)
        init_db(self.engine)
        self.session_factory = get_session_factory(self.engine)
        self.repository = NDRRepository(self.session_factory)

        use_sa = (
            use_sqlalchemy_stores
            if use_sqlalchemy_stores is not None
            else (not str(self.engine.url).startswith("sqlite"))
        )

        self.conv_store = ConversationStore(
            db_path=conv_db_path,
            session_factory=self.session_factory if use_sa else None,
        )
        self.opt_out_store = OptOutStore(
            secret_path=opt_out_secret_path,
            db_path=opt_out_db_path,
            session_factory=self.session_factory if use_sa else None,
        )
        self.opt_out_service = OptOutService(store=self.opt_out_store)

        if adapter is None:
            provider = os.getenv("MESSAGING_PROVIDER", "mock").lower()
            if provider == "whatsapp":
                adapter = WhatsAppBusinessAdapter()
            else:
                adapter = MockMessagingAdapter(
                    webhook_secret=os.getenv("MESSAGING_WEBHOOK_SECRET", "mock-webhook-secret")
                )
        self.messaging_adapter = adapter
        self.messaging_service = OutboundMessagingService(
            opt_out_service=self.opt_out_service,
            adapter=self.messaging_adapter,
        )

        llm_client = None
        if os.getenv("LLM_API_KEY"):
            llm_client = OpenAICompatibleLLMClient()
        self.intent_extractor = IntentExtractorService(llm_client=llm_client)

        self.conversation_engine = ConversationEngine(
            store=self.conv_store,
            messaging_service=self.messaging_service,
            opt_out_service=self.opt_out_service,
            intent_extractor=self.intent_extractor,
        )

        if tms_client is None:
            tms_base = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")
            tms_key = os.getenv("TMS_API_KEY", "")
            tms_client = TMSClient(tms_base, tms_key)
            tms_client.idempotency_store = IdempotencyStore(
                db_path=idempotency_db_path,
                session_factory=self.session_factory if use_sa else None,
            )
        self.tms_client = tms_client

        self.brand_store = BrandConfigStore()
        self.resolution_service = ResolutionService(
            repository=self.repository,
            conversation_store=self.conv_store,
            tms_client=self.tms_client,
        )


_container: Optional[AppContainer] = None


def get_container() -> AppContainer:
    global _container
    if _container is None:
        _container = AppContainer()
    return _container


def set_container(container: Optional[AppContainer]) -> None:
    global _container
    _container = container
