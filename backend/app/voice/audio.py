"""PCM16 <-> float conversion with the standard library (no numpy needed at these rates)."""

from array import array


def pcm16_to_floats(data: bytes) -> list[float]:
    samples = array("h")
    samples.frombytes(data[: len(data) - len(data) % 2])
    return [s / 32768.0 for s in samples]


def floats_to_pcm16(samples: list[float]) -> bytes:
    return array("h", (int(max(-1.0, min(1.0, s)) * 32767) for s in samples)).tobytes()
