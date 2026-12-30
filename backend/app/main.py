import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agent.agent import warm_up
from app.agent.wording import fixed_phrases
from app.core.config import Settings, get_settings
from app.core.db import make_engine
from app.core.errors import register_error_handlers
from app.core.exceptions import AppError
from app.core.logging import setup_logging
from app.middleware.access_log import AccessLogMiddleware
from app.middleware.request_id import RequestIdMiddleware
from app.providers.llm import build_llm
from app.providers.llm.base import LlmProvider
from app.providers.llm.lm_studio import LmStudioProvider
from app.providers.speech_loader import Speech, load_speech
from app.providers.tts.cached import CachedTts
from app.routes import calls, health, metrics, staff
from app.routes import settings as settings_routes
from app.services.health import HealthService
from app.services.metrics import LatencyStats
from app.services.requests import RequestService
from app.services.staff import EventBus, StaffService

log = logging.getLogger(__name__)
REPLAY_EVERY_S = 15.0
KEEP_WARM_EVERY_S = 240.0  # LM Studio unloads idle models; a reload mid-call misses the first-word limit


async def _keep_llm_warm(llm: LmStudioProvider, staff: StaffService) -> None:
    """Between calls, touch the model now and then so LM Studio keeps it loaded (and reloads it before the next
    caller, not during their first turn, if it was unloaded anyway). Skipped while calls are running."""
    while True:
        if not staff.active_calls:  # a live call already keeps it warm
            try:
                await llm.ensure_loaded()
            except AppError as exc:
                log.warning("the LM Studio model could not be loaded", extra={"reason": exc.message})
            await warm_up(llm)
        await asyncio.sleep(KEEP_WARM_EVERY_S)


async def _replay_spool(requests: RequestService) -> None:
    """Send requests saved locally while Postgres was down (R8)."""
    while True:
        await asyncio.sleep(REPLAY_EVERY_S)
        try:
            await requests.replay()
        except Exception:
            log.exception("spool replay failed")


def create_app(
    settings: Settings | None = None, llm: LlmProvider | None = None, speech: Speech | None = None
) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url)
        provider = llm or build_llm(settings)
        loaded = speech or await asyncio.to_thread(
            load_speech, settings.models_dir, settings.stt_threads, settings.tts_threads
        )
        if loaded.tts is not None and not isinstance(loaded.tts, CachedTts):
            loaded.tts = CachedTts(loaded.tts)
            await loaded.tts.prewarm(fixed_phrases())  # fixed sentences play with no TTS wait
        if speech is None and loaded.stt is not None:  # the real model only
            try:  # the first transcription is slow (6 s seen): pay it at startup, not on a caller's first turn
                await loaded.stt.transcribe([0.0] * 16_000)
            except Exception:
                log.warning("stt warm-up failed")
        app.state.settings = settings
        app.state.llm = provider
        app.state.speech = loaded
        app.state.health = HealthService(loaded, engine, provider)
        app.state.requests = RequestService(engine, spool_path=settings.spool_path)
        app.state.staff = StaffService(engine, EventBus())
        app.state.metrics = LatencyStats()
        # Real model only: load it and cache the system prompt without holding up startup.
        # The unwrapped provider: loading the model can take longer than the first-token limit.
        real_llm = llm is None and settings.llm_provider != "fake"
        local = getattr(provider, "local", provider)  # kept warm even on Groq: it takes over if Groq fails
        inner = getattr(local, "inner", local)
        warming = asyncio.create_task(_keep_llm_warm(inner, app.state.staff)) if real_llm else None
        replaying = asyncio.create_task(_replay_spool(app.state.requests))
        yield
        replaying.cancel()
        if warming:
            warming.cancel()
        await provider.aclose()
        await engine.dispose()

    app = FastAPI(title="GP voice receptionist", lifespan=lifespan)
    register_error_handlers(app)

    # Starlette runs the last added middleware first, so add in reverse:
    # request ID (outermost) -> access log -> CORS.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIdMiddleware)

    app.include_router(health.router)
    app.include_router(calls.router)
    app.include_router(staff.router)
    app.include_router(metrics.router)
    app.include_router(settings_routes.router)
    return app
