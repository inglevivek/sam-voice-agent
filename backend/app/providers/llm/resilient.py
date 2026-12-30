"""Wraps any LLM provider so a slow or dead model never stalls a call (phase 5).

- No first token within `first_token_s`: ProviderTimeout, and the agent retries.
- `failures` failures in a row: the breaker opens and calls fail at once for `cooldown_s` (no 5 s wait per turn
  while LM Studio is down), then one call is let through to test it.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from app.core.devtrace import trace
from app.core.exceptions import ProviderError, ProviderTimeout, ProviderUnavailable
from app.providers.llm.base import LlmProvider, Message

log = logging.getLogger(__name__)


class ResilientLlmProvider:
    def __init__(self, inner: LlmProvider, first_token_s: float, failures: int, cooldown_s: float) -> None:
        self.inner = inner
        self.first_token_s = first_token_s
        self.max_failures = failures
        self.cooldown_s = cooldown_s
        self._failures = 0
        self._open_until = 0.0

    @property
    def is_open(self) -> bool:
        return time.monotonic() < self._open_until

    async def stream_json(self, messages: list[Message], schema: dict[str, Any]) -> AsyncIterator[str]:
        if self.is_open:
            trace("llm", "breaker open: LLM skipped")
            raise ProviderUnavailable()
        stream = self.inner.stream_json(messages, schema)
        try:
            try:
                first = await asyncio.wait_for(anext(stream), self.first_token_s)
            except TimeoutError as exc:
                raise ProviderTimeout() from exc
            except StopAsyncIteration:
                return
            yield first
            async for chunk in stream:
                yield chunk
        except ProviderError:
            self._failed()
            raise
        finally:
            await stream.aclose()
        self._failures = 0

    def _failed(self) -> None:
        self._failures += 1
        if self._failures >= self.max_failures:
            self._open_until = time.monotonic() + self.cooldown_s
            self._failures = 0
            log.warning("llm breaker open", extra={"cooldown_s": self.cooldown_s})

    async def context_window(self) -> int | None:
        return await self.inner.context_window()

    async def health(self) -> str:
        status = await self.inner.health()
        if status == "ok" and self.is_open:
            return "paused after repeated failures"
        return status

    async def aclose(self) -> None:
        await self.inner.aclose()
