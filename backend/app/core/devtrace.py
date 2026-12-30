"""Dev mode: what the backend did during a call, sent live to the browser's dev panel.

A call session in dev mode sets a sink for its own context; `trace()` anywhere in that call's tasks reaches it.
Outside dev mode `trace()` does nothing. Unlike the logs, traces carry the caller's details in full: dev mode is
only allowed when APP_ENV=dev (a local demo, the caller is the developer).
"""

from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

Sink = Callable[[str, str, dict[str, Any]], None]
_sink: ContextVar[Sink | None] = ContextVar("dev_sink", default=None)


def set_sink(sink: Sink | None) -> None:
    _sink.set(sink)


def trace(kind: str, message: str, **data: Any) -> None:
    """kind: speech, stt, llm, tool, agent, tts, db, call."""
    if (sink := _sink.get()) is not None:
        sink(kind, message, data)
