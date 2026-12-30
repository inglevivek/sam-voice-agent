"""Serves pre-synthesised audio for the agent's fixed sentences; everything else goes to the real TTS.

Only sentences passed to prewarm() are cached, so caller details are never kept in memory past the call.
"""

import re

from app.providers.speech import SpeechAudio, TtsProvider

_SENTENCE_END = re.compile(r"(?<=[.?!])\s+")


def sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_END.split(text.strip()) if s]


class CachedTts:
    def __init__(self, inner: TtsProvider) -> None:
        self.inner = inner
        self.sample_rate = inner.sample_rate
        self._cache: dict[str, SpeechAudio] = {}

    async def prewarm(self, texts: list[str]) -> int:
        for text in texts:
            for sentence in sentences(text):
                if sentence not in self._cache:
                    self._cache[sentence] = await self.inner.synthesize(sentence)
        return len(self._cache)

    def cached(self, text: str) -> bool:
        return text in self._cache

    async def synthesize(self, text: str) -> SpeechAudio:
        return self._cache.get(text) or await self.inner.synthesize(text)
