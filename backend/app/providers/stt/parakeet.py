import asyncio
from pathlib import Path

import sherpa_onnx

from app.core.exceptions import ProviderTimeout, ProviderUnavailable


class ParakeetStt:
    def __init__(self, model_dir: str, num_threads: int = 2, timeout_s: float = 10.0) -> None:
        d = Path(model_dir)
        self._rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"),
            decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"),
            tokens=str(d / "tokens.txt"),
            num_threads=num_threads,
            model_type="nemo_transducer",
        )
        self._timeout_s = timeout_s
        # shortcut: one decode at a time; revisit with the load test in phase 6.
        self._lock = asyncio.Lock()

    def _decode(self, samples: list[float]) -> str:
        # Parakeet returned nothing, or lost the first digit, for phone numbers that start abruptly.
        text = self._decode_padded(samples, 0.3)
        return text if text or len(samples) < 16_000 else self._decode_padded(samples, 1.0)

    def _decode_padded(self, samples: list[float], pad_s: float) -> str:
        pad = [0.0] * int(16_000 * pad_s)
        stream = self._rec.create_stream()
        stream.accept_waveform(16_000, [*pad, *samples, *pad])
        self._rec.decode_stream(stream)
        return stream.result.text.strip()

    async def transcribe(self, samples: list[float]) -> str:
        async with self._lock:
            try:
                return await asyncio.wait_for(asyncio.to_thread(self._decode, samples), self._timeout_s)
            except TimeoutError as exc:
                raise ProviderTimeout() from exc
            except Exception as exc:
                raise ProviderUnavailable() from exc
