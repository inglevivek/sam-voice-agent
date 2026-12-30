import asyncio
from pathlib import Path

import sherpa_onnx

from app.core.exceptions import ProviderTimeout, ProviderUnavailable
from app.providers.speech import SpeechAudio


class PiperTts:
    def __init__(self, model_dir: str, voice: str, num_threads: int = 2, timeout_s: float = 10.0) -> None:
        d = Path(model_dir)
        config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(d / f"{voice}.onnx"),
                    tokens=str(d / "tokens.txt"),
                    data_dir=str(d / "espeak-ng-data"),
                ),
                num_threads=num_threads,
                provider="cpu",
            ),
            max_num_sentences=1,
        )
        self._tts = sherpa_onnx.OfflineTts(config)
        self.sample_rate = self._tts.sample_rate
        self._timeout_s = timeout_s
        self._lock = asyncio.Lock()  # shortcut: one synthesis at a time; revisit with the phase 6 load test.

    def _generate(self, text: str) -> SpeechAudio:
        audio = self._tts.generate(text, sid=0, speed=1.0)
        if len(audio.samples) == 0:
            # sherpa-onnx 2.x stopped phonemising Piper text and returns silence: keep sherpa-onnx<2.
            raise ProviderUnavailable("Text to speech produced no audio.")
        return SpeechAudio(samples=list(audio.samples), sample_rate=audio.sample_rate)

    async def synthesize(self, text: str) -> SpeechAudio:
        async with self._lock:
            try:
                return await asyncio.wait_for(asyncio.to_thread(self._generate, text), self._timeout_s)
            except TimeoutError as exc:
                raise ProviderTimeout() from exc
            except ProviderUnavailable:
                raise
            except Exception as exc:
                raise ProviderUnavailable() from exc
