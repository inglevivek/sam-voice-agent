"""Drive a real call against a running backend, with Piper's voice as the caller. Seed of the phase 6 eval runner.

Usage:  uv run python -m scripts.drive_call [ws://localhost:8000/ws/calls] [../models]
Speaks each caller line in real time (20 ms frames), waits for the agent to finish talking, prints the call.
"""

import asyncio
import json
import sys
import time
from array import array

import websockets

from app.core import model_files
from app.providers.tts.piper import PiperTts

LINES = [
    "Hi, I'd like to book an appointment please.",
    "My name is Jane Smith.",
    "The first of February, nineteen eighty.",
    "Oh seven seven oh oh, nine oh oh, one two three.",
    "I've had a cough for three weeks.",
    "Yes, that's right.",
    "No, that's everything, thanks. Bye.",
]
FRAME = 320  # 20 ms at 16 kHz


def to_frames(samples: list[float], rate: int) -> list[bytes]:
    step = rate / 16_000
    s16 = [samples[int(i * step)] for i in range(int(len(samples) / step))] + [0.0] * 16_000  # 1 s silence
    pcm = array("h", (int(max(-1, min(1, s)) * 32767) for s in s16)).tobytes()
    return [pcm[i : i + FRAME * 2] for i in range(0, len(pcm), FRAME * 2)]


async def agent_turn(ws, out_rate: int) -> dict:
    """Read until the state event; then wait as long as the agent's audio takes to play."""
    audio_bytes = 0
    while True:
        try:
            msg = await asyncio.wait_for(ws.recv(), 60)
        except websockets.ConnectionClosed:
            print("  (the agent hung up)")
            return {"ended": True, "state": "ended", "details": {}}
        if isinstance(msg, bytes):
            audio_bytes += len(msg)
            continue
        event = json.loads(msg)
        if event["type"] == "transcript":
            print(f"  {event['role']:>6}: {event['text']}")
        elif event["type"] == "dev":
            print(f"      [{event['t_ms'] / 1000:6.2f}s {event['kind']:>6}] {event['message'][:110]}")
        elif event["type"] == "error":
            print(f"  ERROR {event['code']}: {event['message']}")
        elif event["type"] == "state":
            await asyncio.sleep(audio_bytes / 2 / out_rate + 0.3)
            return event


async def main(url: str, models: str) -> None:
    tts = PiperTts(f"{models}/{model_files.TTS.dest}", voice=model_files.TTS_VOICE)
    async with websockets.connect(url, origin="http://localhost:3000", max_size=None) as ws:
        started = json.loads(await ws.recv())
        print(f"call {started['call_id']}")
        state = await agent_turn(ws, started["sample_rate"])
        for line in LINES:
            if state.get("ended"):
                break
            audio = await tts.synthesize(line)
            t = time.perf_counter()
            for frame in to_frames(audio.samples, audio.sample_rate):
                await ws.send(frame)
                await asyncio.sleep(0.02)
            state = await agent_turn(ws, started["sample_rate"])
            print(f"  [{state['state']}] {time.perf_counter() - t:.1f}s incl. speaking")
        print("final state:", state["state"], state["details"])


if __name__ == "__main__":
    asyncio.run(
        main(
            sys.argv[1] if len(sys.argv) > 1 else "ws://localhost:8000/ws/calls",
            sys.argv[2] if len(sys.argv) > 2 else "../models",
        )
    )
