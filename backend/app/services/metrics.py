"""Per-turn latency from recent calls, for the latency dashboard (R13). Timings only: no caller details."""

from collections import deque
from typing import Any

KEYS = ("stt_ms", "agent_first_ms", "first_audio_ms", "turn_done_ms")


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))], 1)


class LatencyStats:
    def __init__(self, size: int = 500) -> None:
        self.turns: deque[dict[str, Any]] = deque(maxlen=size)  # shortcut: in memory, lost on restart

    def add(self, timings: dict[str, Any]) -> None:
        self.turns.append({k: timings.get(k) for k in KEYS})

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {"turns": len(self.turns), "target_first_audio_ms": 500}
        for k in KEYS:
            vals = [t[k] for t in self.turns if isinstance(t.get(k), (int, float))]
            out[k] = {"p50": _pct(vals, 50), "p95": _pct(vals, 95), "max": max(vals) if vals else None}
        first = [t["first_audio_ms"] for t in self.turns if isinstance(t.get("first_audio_ms"), (int, float))]
        out["within_target"] = round(sum(v <= 500 for v in first) / len(first), 3) if first else None
        out["recent_first_audio_ms"] = first[-50:]
        return out
