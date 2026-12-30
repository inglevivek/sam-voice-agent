import sherpa_onnx

WINDOW = 512  # Silero VAD's window at 16 kHz
PRE_ROLL = 4_800  # 0.3 s of audio kept from before each segment: Silero clips the first sound of some words
KEEP = 31 * 16_000  # audio remembered for that, a little over the detector's own 30 s buffer


class SileroVad:
    def __init__(self, model_path: str, min_silence_s: float = 0.5) -> None:
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = model_path
        config.silero_vad.min_silence_duration = min_silence_s
        config.silero_vad.min_speech_duration = 0.25
        config.silero_vad.threshold = 0.5
        config.sample_rate = 16_000
        self._vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=30)
        self._pending: list[float] = []
        self._heard: list[float] = []  # recent audio, for the pre-roll
        self._heard_from = 0  # sample number of its first sample
        self._last_end = 0  # sample number where the previous segment ended

    def accept(self, samples: list[float]) -> list[list[float]]:
        self._pending.extend(samples)
        while len(self._pending) >= WINDOW:
            self._vad.accept_waveform(self._pending[:WINDOW])
            self._heard += self._pending[:WINDOW]
            del self._pending[:WINDOW]
        if (extra := len(self._heard) - KEEP) > 16_000:  # trimmed a second at a time
            del self._heard[:extra]
            self._heard_from += extra
        segments = []
        while not self._vad.empty():
            start, samples = self._vad.front.start, list(self._vad.front.samples)
            begin = max(start - PRE_ROLL, self._last_end, self._heard_from)
            segments.append(self._heard[begin - self._heard_from : max(0, start - self._heard_from)] + samples)
            self._last_end = start + len(samples)
            self._vad.pop()
        return segments

    @property
    def speech_active(self) -> bool:
        return self._vad.is_speech_detected()


class SileroVadFactory:
    def __init__(self, model_path: str) -> None:
        self.model_path = model_path
        SileroVad(model_path)  # fail at startup, not on the first call, if the model is broken

    def create(self) -> SileroVad:
        return SileroVad(self.model_path)
