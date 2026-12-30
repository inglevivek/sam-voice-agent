"""Contracts for the speech providers. Audio is float samples in [-1, 1]; STT and VAD take 16 kHz."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class SpeechAudio:
    samples: list[float]
    sample_rate: int


class Vad(Protocol):
    """Per call: holds that call's audio state."""

    def accept(self, samples: list[float]) -> list[list[float]]:
        """Feed audio; return any speech segments that just ended."""
        ...

    @property
    def speech_active(self) -> bool: ...


class VadFactory(Protocol):
    def create(self) -> Vad: ...


class SttProvider(Protocol):
    async def transcribe(self, samples: list[float]) -> str:
        """Raises ProviderTimeout or ProviderUnavailable."""
        ...


class TtsProvider(Protocol):
    sample_rate: int

    async def synthesize(self, text: str) -> SpeechAudio:
        """Raises ProviderTimeout or ProviderUnavailable."""
        ...
