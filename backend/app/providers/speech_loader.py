"""Load the speech models at startup. A missing or broken model leaves that slot empty: /readyz reports it."""

import logging
from dataclasses import dataclass
from pathlib import Path

from app.core import model_files
from app.providers.speech import SttProvider, TtsProvider, VadFactory

log = logging.getLogger(__name__)


@dataclass
class Speech:
    vad: VadFactory | None = None
    stt: SttProvider | None = None
    tts: TtsProvider | None = None

    @property
    def complete(self) -> bool:
        return self.vad is not None and self.stt is not None and self.tts is not None


def load_speech(models_dir: str, stt_threads: int = 2, tts_threads: int = 2) -> Speech:
    root = Path(models_dir)
    speech = Speech()

    def present(bundle: model_files.ModelBundle) -> bool:
        return all((root / p).exists() for p in bundle.required)

    if present(model_files.VAD):
        try:
            from app.providers.vad.silero import SileroVadFactory

            speech.vad = SileroVadFactory(str(root / model_files.VAD.dest))
        except Exception:
            log.exception("VAD model failed to load")
    if present(model_files.STT):
        try:
            from app.providers.stt.parakeet import ParakeetStt

            speech.stt = ParakeetStt(str(root / model_files.STT.dest), num_threads=stt_threads)
        except Exception:
            log.exception("STT model failed to load")
    if present(model_files.TTS):
        try:
            from app.providers.tts.piper import PiperTts

            speech.tts = PiperTts(
                str(root / model_files.TTS.dest), voice=model_files.TTS_VOICE, num_threads=tts_threads
            )
        except Exception:
            log.exception("TTS model failed to load")
    return speech
