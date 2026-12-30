"""The LLM calls use, chosen on the settings page: LM Studio on this computer, or Groq.

If Groq fails or is over its rate limit, LM Studio answers that step instead, so the call carries on.
"""

import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from app.core.config import Settings
from app.core.devtrace import trace
from app.core.exceptions import ProviderError
from app.providers.llm.base import LlmProvider, Message
from app.providers.llm.groq import MODELS, GroqProvider
from app.providers.llm.lm_studio import LmStudioProvider

log = logging.getLogger(__name__)
ProviderName = Literal["lm_studio", "groq"]


class LlmSwitch:
    def __init__(
        self,
        settings: Settings,
        local: LlmProvider,
        groq: GroqProvider | None = None,
        lm_studio: LmStudioProvider | None = None,
    ) -> None:
        self.local = local
        self.lm_studio = lm_studio  # the provider inside `local`, to list and change its model
        self.groq = groq
        if groq is None and settings.groq_api_key:
            self.groq = GroqProvider(
                settings.groq_api_key, settings.groq_model, settings.groq_timeout_s, settings.llm_temperature
            )
        self.provider: ProviderName = "groq" if settings.llm_provider == "groq" else "lm_studio"
        self.groq_model = settings.groq_model
        self._path = Path(settings.settings_path)
        self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
            provider, model = saved["provider"], saved["groq_model"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("saved settings not readable: using the environment")
            return
        if provider in ("lm_studio", "groq") and model in MODELS:
            self._apply(provider, model)
        local_model = saved.get("local_model")  # not in files saved before it could be chosen
        if self.lm_studio and isinstance(local_model, str) and local_model:
            self.lm_studio.model = local_model

    def _apply(self, provider: ProviderName, groq_model: str) -> None:
        self.provider, self.groq_model = provider, groq_model
        if self.groq and self.groq.model != groq_model:
            self.groq.model = groq_model
            self.groq.forget_health()

    def choose(self, provider: ProviderName, groq_model: str) -> None:
        """Takes effect from the next thing a caller says. Raises OSError if it can't be saved."""
        saved = {"provider": provider, "groq_model": groq_model}
        if self.lm_studio:
            saved["local_model"] = self.lm_studio.model
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(saved), encoding="utf-8")
        self._apply(provider, groq_model)

    async def stream_json(self, messages: list[Message], schema: dict[str, Any]) -> AsyncIterator[str]:
        if self.provider == "groq" and self.groq:
            try:
                async for chunk in self.groq.stream_json(messages, schema):
                    yield chunk
                return
            except ProviderError as exc:  # Groq replies in one piece, so nothing has been said yet
                log.warning("groq failed: using LM Studio", extra={"code": exc.code})
                trace("llm", f"Groq failed ({exc.code}): LM Studio answers instead")
        stream = self.local.stream_json(messages, schema)
        try:
            async for chunk in stream:
                yield chunk
        finally:
            await stream.aclose()  # a barge-in must stop LM Studio at once

    async def context_window(self) -> int | None:
        return await self.local.context_window()  # the smaller one, so the prompt fits if LM Studio takes over

    async def groq_health(self) -> str:
        return await self.groq.health() if self.groq else "no API key"

    async def health(self) -> str:
        if self.provider == "lm_studio":
            return await self.local.health()
        status = await self.groq_health()
        return "ok" if status == "ok" else f"Groq: {status}"

    async def aclose(self) -> None:
        await self.local.aclose()
        if self.groq:
            await self.groq.aclose()
