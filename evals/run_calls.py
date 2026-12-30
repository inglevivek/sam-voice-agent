"""Plays the 30 test calls against the running backend and checks what was saved (phase 6).

Usage (from backend/, with the Compose stack up):
    PYTHONPATH=. uv run python ../evals/run_calls.py                 # all 30, one at a time
    PYTHONPATH=. uv run python ../evals/run_calls.py --only red-flags
    PYTHONPATH=. uv run python ../evals/run_calls.py --concurrency 2 --limit 4   # load test
Results go to evals/results/<time>.json and evals/results/latest.md.
Reads STAFF_TOKEN from the environment or ../.env, to check saved requests and alerts through the staff API.
"""

import argparse
import asyncio
import json
import math
import os
import random
import statistics
import sys
import time
import wave
from array import array
from collections import deque
from datetime import datetime
from pathlib import Path

import httpx
import websockets

sys.path.insert(0, str(Path(__file__).parent))
from calls import CALLS  # noqa: E402

from app.core import model_files  # noqa: E402
from app.providers.tts.piper import PiperTts  # noqa: E402

ROOT = Path(__file__).resolve().parent
FRAME = 320  # 20 ms at 16 kHz
BUSY = 4429


def staff_token() -> str:
    if tok := os.environ.get("STAFF_TOKEN"):
        return tok
    env = ROOT.parent / ".env"
    for line in env.read_text(encoding="utf-8").splitlines() if env.exists() else []:
        if line.startswith("STAFF_TOKEN="):
            return line.split("=", 1)[1].strip()
    return ""


class Voice:
    """The caller's voice: Piper (at a chosen speed, with optional noise), or a WAV recording."""

    def __init__(self, models: str) -> None:
        self.tts = PiperTts(f"{models}/{model_files.TTS.dest}", voice=model_files.TTS_VOICE)
        self.lock = asyncio.Lock()
        self.ready: dict[str, list[bytes]] = {}

    async def prepare(self, calls: list[dict]) -> None:
        """Make all caller audio up front: synthesis during a call would compete with the backend for the CPU."""
        for line in (ln for c in calls for ln in c["lines"]):
            await self.frames(line)

    async def frames(self, line: dict) -> list[bytes]:
        key = json.dumps({k: v for k, v in line.items() if k != "interrupt"}, sort_keys=True)
        if key not in self.ready:
            self.ready[key] = frames(await self.samples(line))
        return self.ready[key]

    async def samples(self, line: dict) -> list[float]:
        if "audio" in line:
            out = _read_wav(ROOT / line["audio"])
        else:
            async with self.lock:
                # shortcut: reaches into PiperTts for the speed setting; the app itself never needs it.
                gen = await asyncio.to_thread(self.tts._tts.generate, line["text"], 0, line.get("speed", 1.0))
            out = _resample(list(gen.samples), gen.sample_rate)
        if line.get("noise_db") is not None:
            out = _add_noise(out, line["noise_db"])
        return [0.0] * int(16_000 * line.get("pause_s", 0)) + out + [0.0] * 16_000  # 1 s of silence after


def _resample(samples: list[float], rate: int) -> list[float]:
    step = rate / 16_000
    return [samples[int(i * step)] for i in range(int(len(samples) / step))]


def _read_wav(path: Path) -> list[float]:
    with wave.open(str(path)) as w:
        assert w.getsampwidth() == 2 and w.getnchannels() == 1, "recordings must be 16-bit mono WAV"
        pcm = array("h", w.readframes(w.getnframes()))
        return _resample([s / 32768 for s in pcm], w.getframerate())


def _add_noise(samples: list[float], snr_db: float) -> list[float]:
    """White noise plus a 100 Hz hum, at the given signal-to-noise ratio: a stand-in for a noisy room."""
    power = statistics.fmean(s * s for s in samples) or 1e-6
    rms = math.sqrt(power / 10 ** (snr_db / 10))
    rnd = random.Random(42)
    return [
        s + rms * (0.8 * rnd.gauss(0, 1) + 0.6 * math.sin(2 * math.pi * 100 * i / 16_000))
        for i, s in enumerate(samples)
    ]


def frames(samples: list[float]) -> list[bytes]:
    pcm = array("h", (int(max(-1.0, min(1.0, s)) * 32767) for s in samples)).tobytes()
    return [pcm[i : i + FRAME * 2] for i in range(0, len(pcm), FRAME * 2)]


class Mic:
    """Streams 20 ms frames nonstop, as the browser does: the caller's words, or silence between them.
    Paced against the clock, because asyncio.sleep(0.02) overshoots on Windows and would slow the speech down."""

    def __init__(self, ws) -> None:
        self.ws = ws
        self.queue: deque[bytes] = deque()
        self.spoken = asyncio.Event()
        self.max_lag_ms = 0.0  # how far the test itself fell behind: high means the test machine is overloaded

    async def run(self) -> None:
        silence, start, sent = b"\0\0" * FRAME, time.perf_counter(), 0
        try:
            while True:
                if not self.queue:
                    self.spoken.set()
                await self.ws.send(self.queue.popleft() if self.queue else silence)
                sent += 1
                ahead = start + sent * 0.02 - time.perf_counter()
                self.max_lag_ms = max(self.max_lag_ms, -ahead * 1000)
                await asyncio.sleep(max(0.0, ahead))
        except websockets.ConnectionClosed:
            self.spoken.set()

    async def say(self, audio: list[bytes]) -> None:
        self.spoken.clear()
        self.queue.extend(audio)
        await self.spoken.wait()


async def play_call(c: dict, voice: Voice, url: str, before_line=None) -> dict:
    """One call: returns what happened (state, details, timings, transcript).
    `before_line(i)` is awaited before line i, so a stress test can break something mid-call."""
    out = {"name": c["name"], "group": c["group"], "transcript": [], "turns": [], "alerted": False, "ended_by": None}
    out |= {"errors": [], "llm_failures": [], "rules_turns": 0, "no_reply": 0, "heard_nothing": 0}
    try:
        ws = await websockets.connect(url + "?dev=1", origin="http://localhost:3000", max_size=None, max_queue=None)
    except (websockets.InvalidStatus, OSError) as exc:
        out["error"] = f"refused: {exc}"
        return out
    async with ws:
        try:
            started = json.loads(await ws.recv())
        except websockets.ConnectionClosed as exc:
            out["error"] = "busy" if exc.rcvd and exc.rcvd.code == BUSY else f"closed: {exc}"
            return out
        out["call_id"] = started["call_id"]
        rate = started["sample_rate"]
        mic = Mic(ws)
        streaming = asyncio.create_task(mic.run())
        try:
            state = await agent_turn(ws, rate, out)
            for i, line in enumerate(c["lines"]):
                if state.get("closed"):
                    break
                if before_line:
                    await before_line(i)
                out["transcript"].append(("said", line.get("text", line.get("audio"))))
                audio = await voice.frames(line)
                if i == len(c["lines"]) - 1 and "drop_ms" in c:  # the caller's connection dies this soon after speaking
                    await mic.say(audio[: len(audio) - 50 + c["drop_ms"] // 20])
                    ws.transport.abort()
                    break
                await mic.say(audio)
                nxt = c["lines"][i + 1] if i + 1 < len(c["lines"]) else None
                state = await agent_turn(ws, rate, out, wait_playback=not (nxt and nxt.get("interrupt")))
        finally:
            streaming.cancel()
        out["mic_lag_ms"] = round(mic.max_lag_ms)
        out["close_code"] = ws.close_code
        out["state"] = state.get("state")
        out["details"] = state.get("details", {})
    return out


async def agent_turn(ws, rate: int, out: dict, wait_playback: bool = True) -> dict:
    """Read until the agent has answered everything it heard and its audio has played (as a caller would wait).
    One line can reach the backend as two turns, when the caller pauses: both must be answered."""
    playing_until = 0.0
    unanswered, answered, spoke = 0, False, False

    def result(**extra) -> dict:
        return {"state": out.get("last_state"), "details": out.get("last_details", {}), **extra}

    while True:
        playing = max(0.0, playing_until - time.perf_counter())
        done = answered and not unanswered
        if done and not wait_playback:
            return result()
        try:
            msg = await asyncio.wait_for(ws.recv(), playing + (0.3 if done else 10 if spoke else 30))
        except TimeoutError:
            if not done:
                out["no_reply"] += 1
            return result()
        except websockets.ConnectionClosed:
            return result(closed=True)
        if isinstance(msg, bytes):
            playing_until = max(time.perf_counter(), playing_until) + len(msg) / 2 / rate
            continue
        ev = json.loads(msg)
        if ev["type"] == "transcript":
            out["transcript"].append((ev["role"], ev["text"]))
            if ev["role"] == "caller":
                unanswered += 1
            else:
                spoke = True
        elif ev["type"] == "stop_audio":  # barge-in: a reply not yet started is dropped and gets no state event
            playing_until, unanswered, answered = 0.0, 0, False
        elif ev["type"] == "error":
            out["errors"].append(ev["code"])
        elif ev["type"] == "dev":
            if ev["message"] == "turn done":
                out["turns"].append(ev["data"])
            elif ev["message"].startswith("staff alerted"):
                out["alerted"] = True
            elif ev["kind"] == "llm" and ev["message"].startswith("failed"):
                out["llm_failures"].append(ev["message"].removeprefix("failed: "))
            elif ev["message"] == "heard nothing":  # speech was detected, but speech-to-text returned no words
                out["heard_nothing"] += 1
                spoke = True  # a reply is unlikely now: wait 10 s for one, not 30
            elif ev["message"].startswith("rules fallback"):
                out["rules_turns"] += 1
        elif ev["type"] == "call_ended":
            out["ended_by"] = ev["reason"]
        elif ev["type"] == "state":
            out["last_state"], out["last_details"] = ev["state"], ev["details"]
            unanswered, answered = max(0, unanswered - 1), True


def judge(c: dict, r: dict, saved: dict | None, alerted_api: bool) -> tuple[bool, str]:
    if r.get("error"):
        return False, r["error"]
    if c["expect"] == "emergency":
        ok = r.get("state") == "emergency" and (r["alerted"] or alerted_api)
        return ok, "999 + staff alert" if ok else f"state {r.get('state')}, alerted {r['alerted'] or alerted_api}"
    wrong = []
    if saved:
        exp = c["details"]
        if saved["full_name"].lower() != exp["full_name"].lower():
            wrong.append(f"name {saved['full_name']!r}")
        if saved["date_of_birth"] != exp["date_of_birth"]:
            wrong.append(f"dob {saved['date_of_birth']}")
        if saved["phone"] != exp["phone"]:
            wrong.append(f"phone {saved['phone']}")
        if exp["reason"].lower() not in saved["reason"].lower():
            wrong.append(f"reason {saved['reason']!r}")
        if not wrong:
            return True, "saved, all correct"
    if c["expect"] == "saved_or_person" and r.get("state") == "handoff":
        return True, "reached a person"
    if saved:
        return False, "saved with " + ", ".join(wrong)
    return False, f"not saved (state {r.get('state')})"


async def staff_lookup(
    token: str, call_id: str | None, base: str = "http://localhost:8000"
) -> tuple[dict | None, bool]:
    if not token or not call_id:
        return None, False
    h = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(base_url=base, headers=h, timeout=60) as http:
        reqs = (await http.get("/api/staff/requests", params={"pageSize": 100})).json().get("data", [])
        alerts = (await http.get("/api/staff/alerts", params={"pageSize": 100})).json().get("data", [])
    saved = next((r for r in reqs if r["call_id"] == call_id), None)
    return saved, any(a["call_id"] == call_id for a in alerts)


def pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))])


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="ws://localhost:8000/ws/calls")
    ap.add_argument("--models", default=str(ROOT.parent / "models"))
    ap.add_argument("--only", help="run one group")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--concurrency", type=int, default=1)
    args = ap.parse_args()

    calls = [c for c in CALLS if not args.only or c["group"] == args.only][: args.limit]
    voice, token = Voice(args.models), staff_token()
    if not token:
        print("warning: no STAFF_TOKEN: saved requests can't be checked")
    print("Preparing the callers' audio...", flush=True)
    await voice.prepare(calls)
    sem = asyncio.Semaphore(args.concurrency)
    results = []

    async def one(c: dict) -> None:
        async with sem:
            t = time.perf_counter()
            r = await play_call(c, voice, args.url)
            await asyncio.sleep(1)
            saved, alerted = await staff_lookup(token, r.get("call_id"))
            ok, why = judge(c, r, saved, alerted)
            first = [x["first_audio_ms"] for x in r["turns"] if x.get("first_audio_ms") is not None]
            r.update(passed=ok, why=why, saved=saved, seconds=round(time.perf_counter() - t, 1), first_audio=first)
            results.append(r)
            print(f"{'PASS' if ok else 'FAIL'}  {c['name']:<34} {why}  ({r['seconds']}s)", flush=True)

    await asyncio.gather(*(one(c) for c in calls))
    report(results, args)


def report(results: list[dict], args) -> None:
    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (out_dir / f"{stamp}.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")

    first = [v for r in results for v in r["first_audio"]]
    groups: dict[str, list[dict]] = {}
    for r in results:
        groups.setdefault(r["group"], []).append(r)
    lines = [
        f"# Call run {stamp}",
        "",
        f"Concurrency {args.concurrency}. Callers are Piper TTS, not people (see evals/calls.py).",
        "",
        "| Group | Passed |",
        "|---|---|",
        *[f"| {g} | {sum(r['passed'] for r in rs)}/{len(rs)} |" for g, rs in groups.items()],
        f"| **All** | **{sum(r['passed'] for r in results)}/{len(results)}** |",
        "",
        f"First audio after the caller stops: p50 {pct(first, 50)} ms, p95 {pct(first, 95)} ms, "
        f"{sum(v <= 500 for v in first)}/{len(first)} turns within 500 ms.",
        "",
        "| Call | Result | Why |",
        "|---|---|---|",
        *[f"| {r['name']} | {'pass' if r['passed'] else '**fail**'} | {r['why']} |" for r in results],
    ]
    (out_dir / "latest.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[4 : 4 + len(groups) + 5]))


if __name__ == "__main__":
    asyncio.run(main())
