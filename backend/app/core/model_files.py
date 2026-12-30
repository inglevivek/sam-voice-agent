"""Speech model files: where to download them and which files must exist. Used by the download script and /readyz."""

import os
from dataclasses import dataclass

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


@dataclass(frozen=True)
class ModelBundle:
    kind: str
    url: str
    dest: str  # file or directory name under MODELS_DIR
    required: tuple[str, ...]  # paths under MODELS_DIR that must exist


VAD = ModelBundle(
    kind="vad",
    url=f"{RELEASES}/asr-models/silero_vad.onnx",
    dest="silero_vad.onnx",
    required=("silero_vad.onnx",),
)

_STT_DIR = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
STT = ModelBundle(
    kind="stt",
    url=f"{RELEASES}/asr-models/{_STT_DIR}.tar.bz2",
    dest=_STT_DIR,
    required=tuple(
        f"{_STT_DIR}/{f}" for f in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")
    ),
)

# Any Piper voice from the sherpa-onnx "tts-models" release, e.g. en_GB-jenny_dioco-medium, en_GB-dii-high,
# en_GB-alba-medium. Changed 2026-12-24 from alba: jenny_dioco sounds far less robotic at the same speed.
TTS_VOICE = os.environ.get("TTS_VOICE", "en_GB-jenny_dioco-medium")
_TTS_DIR = f"vits-piper-{TTS_VOICE}"
TTS = ModelBundle(
    kind="tts",
    url=f"{RELEASES}/tts-models/{_TTS_DIR}.tar.bz2",
    dest=_TTS_DIR,
    required=tuple(f"{_TTS_DIR}/{f}" for f in (f"{TTS_VOICE}.onnx", "tokens.txt", "espeak-ng-data")),
)

ALL = (VAD, STT, TTS)
