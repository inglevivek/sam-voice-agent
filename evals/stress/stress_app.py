"""The real app plus switches that break speech-to-text or text-to-speech, and process stats.
Runs only in the throwaway stress stack (evals/stress/compose.yaml); the app itself has no such switches."""

import asyncio
from pathlib import Path

from app.core.config import get_settings
from app.core.exceptions import ProviderUnavailable
from app.main import create_app
from app.providers.speech_loader import load_speech

broken: dict[str, bool] = {"stt": False, "tts": False}


class BreakableStt:
    def __init__(self, inner) -> None:
        self.inner = inner

    async def transcribe(self, samples):
        if broken["stt"]:
            raise ProviderUnavailable()
        return await self.inner.transcribe(samples)


class BreakableTts:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.sample_rate = inner.sample_rate

    async def synthesize(self, text):
        if broken["tts"]:
            raise ProviderUnavailable()
        return await self.inner.synthesize(text)


def create():
    settings = get_settings()
    speech = load_speech(settings.models_dir, settings.stt_threads, settings.tts_threads)
    speech.stt, speech.tts = BreakableStt(speech.stt), BreakableTts(speech.tts)
    app = create_app(settings, speech=speech)

    @app.post("/stress/break")
    async def set_broken(changes: dict[str, bool]) -> dict[str, bool]:
        broken.update(changes)
        return broken

    @app.get("/stress/stats")
    async def stats() -> dict[str, int]:
        status = await asyncio.to_thread(Path("/proc/self/status").read_text)
        rss_kb = next(int(ln.split()[1]) for ln in status.splitlines() if ln.startswith("VmRSS"))
        return {
            "active_calls": app.state.staff.active_calls,
            "tasks": len(asyncio.all_tasks()),
            "rss_mb": rss_kb // 1024,
        }

    return app
