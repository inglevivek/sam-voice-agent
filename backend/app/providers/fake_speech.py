"""Fake VAD, STT and TTS for tests: no models, deterministic, can fail on purpose."""

from dataclasses import dataclass, field

from app.core.exceptions import AppError
from app.providers.speech import SpeechAudio


class FakeVad:
    """Any non-silent frame is speech; the first silent frame after speech ends the segment."""

    def __init__(self) -> None:
        self._buf: list[float] = []

    def accept(self, samples: list[float]) -> list[list[float]]:
        if any(abs(s) > 0.01 for s in samples):
            self._buf.extend(samples)
            return []
        if self._buf:
            segment, self._buf = self._buf, []
            return [segment]
        return []

    @property
    def speech_active(self) -> bool:
        return bool(self._buf)


class FakeVadFactory:
    def create(self) -> FakeVad:
        return FakeVad()


@dataclass
class FakeStt:
    transcripts: list[str | AppError] = field(default_factory=list)

    async def transcribe(self, samples: list[float]) -> str:
        step = self.transcripts.pop(0) if self.transcripts else "hello"
        if isinstance(step, AppError):
            raise step
        return step


@dataclass
class FakeTts:
    sample_rate: int = 22_050
    seconds: float = 0.0  # length of the fake audio clip
    fail_with: AppError | None = None
    spoken: list[str] = field(default_factory=list)

    async def synthesize(self, text: str) -> SpeechAudio:
        if self.fail_with:
            raise self.fail_with
        self.spoken.append(text)
        return SpeechAudio(samples=[0.0] * int(self.seconds * self.sample_rate), sample_rate=self.sample_rate)
