"""WebSocket call protocol. Adding a field is allowed; changing or removing one needs a new `type`.

Binary frames:
  browser -> backend: PCM16 little-endian, mono, 16 kHz, 20 ms per frame (640 bytes).
  backend -> browser: PCM16 little-endian, mono, at the `sample_rate` sent in `call_started`.
JSON frames: the models below, each with `type` and `call_id`.
"""

from typing import Literal

from pydantic import BaseModel, Field

IN_SAMPLE_RATE = 16_000
IN_FRAME_BYTES = 640

CallState = Literal["collect", "confirm", "submit", "close", "handoff", "emergency"]


class _Event(BaseModel):
    call_id: str


class CallStarted(_Event):
    type: Literal["call_started"] = "call_started"
    sample_rate: int


class TranscriptEvent(_Event):
    type: Literal["transcript"] = "transcript"
    role: Literal["caller", "agent"]
    text: str
    final: bool = True


class StateEvent(_Event):
    type: Literal["state"] = "state"
    state: CallState
    details: dict[str, str] = Field(default_factory=dict)


class StopAudio(_Event):
    type: Literal["stop_audio"] = "stop_audio"


class CallEnded(_Event):
    """Sent just before the backend closes the call, so the browser can say why."""

    type: Literal["call_ended"] = "call_ended"
    reason: Literal["agent_ended", "transferred", "server_error"]


class DevEvent(_Event):
    """Dev mode only: one thing the backend did (speech, stt, llm, tool, agent, tts, db, call)."""

    type: Literal["dev"] = "dev"
    t_ms: int  # since the call started
    kind: str
    message: str
    data: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class ErrorEvent(_Event):
    type: Literal["error"] = "error"
    code: str
    message: str


# Browser -> backend
class Hangup(BaseModel):
    type: Literal["hangup"]


ClientMessage = Hangup  # add more browser messages as a discriminated union on `type`
