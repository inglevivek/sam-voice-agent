"""Readiness. The LLM never makes the app unready: without it, calls run on rules (R9)."""

import asyncio
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import db
from app.providers.llm.base import LlmProvider
from app.providers.speech_loader import Speech


@dataclass
class Readiness:
    ready: bool
    checks: dict[str, str]


class HealthService:
    def __init__(self, speech: Speech, engine: AsyncEngine, llm: LlmProvider) -> None:
        self.speech = speech
        self.engine = engine
        self.llm = llm

    async def _db_ok(self) -> bool:
        try:
            await asyncio.wait_for(db.ping(self.engine), timeout=2.0)
        except Exception:  # any failure means "not ready", the reason is not the caller's concern
            return False
        return True

    async def readiness(self) -> Readiness:
        checks = {kind: "ok" if getattr(self.speech, kind) is not None else "missing" for kind in ("vad", "stt", "tts")}
        db_ok, llm_status = await asyncio.gather(self._db_ok(), self.llm.health())
        checks["db"] = "ok" if db_ok else "down"
        checks["llm"] = llm_status  # anything but "ok": calls fall back to rules
        ready = all(v == "ok" for k, v in checks.items() if k != "llm")
        return Readiness(ready=ready, checks=checks)
