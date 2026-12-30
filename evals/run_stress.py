"""One command that stress tests the whole app. Exit code: 0 pass, 1 a check failed, 2 could not run.

Usage (from backend/, with Docker and LM Studio running):
    PYTHONPATH=. uv run python ../evals/run_stress.py                   # everything, about 25 minutes
    PYTHONPATH=. uv run python ../evals/run_stress.py --only abuse      # one part: load, drills or abuse
    PYTHONPATH=. uv run python ../evals/run_stress.py --soak 60         # also an hour of calls, looking for leaks
It builds the current code into a throwaway stack (evals/stress/compose.yaml) and removes it afterwards.
Results go to evals/results/stress-<time>.json, .log (backend log) and stress-latest.md
(stress-latest-<part>.md with --only).
"""

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import websockets

sys.path.insert(0, str(Path(__file__).parent))
from calls import CALLS, JANE, booking, call  # noqa: E402
from run_calls import ROOT, Voice, judge, pct, play_call, staff_lookup  # noqa: E402

from app.agent.wording import TROUBLE  # noqa: E402

BASE = "http://127.0.0.1:8010"
WS = "ws://127.0.0.1:8010/ws/calls"
ORIGIN = "http://localhost:3000"
TOKEN = secrets.token_hex(16)
SCRIPTS = {c["name"].split()[0]: c for c in CALLS}
LOAD = [SCRIPTS[f"clear-{i}"] for i in (1, 2, 3, 4)]
TWO_LINES = call("two lines", "drill", booking(*JANE)[:2], "saved")

SLOWDOWN = 1.5  # a level holds if the median first audio stays within this many times the one-call figure
P95_MS = 3000  # ... and 95% of replies start within this (p95 moves too much between runs to compare as a ratio)
LLM_FAILURE_RATE = 0.05  # ... and at most this share of turns lose the LLM
TEST_LAG_MS = 500  # the callers' own audio may run this late before the run is suspect
SLOW_LLM_TURN_MS = 6000  # with the LLM hanging, the caller must still get an answer within this


class LlmProxy:
    """Sits between the backend and LM Studio, so the LLM can "fail" without touching LM Studio itself."""

    def __init__(self, upstream: str) -> None:
        u = urlsplit(upstream)
        self.host = "127.0.0.1" if u.hostname == "host.docker.internal" else u.hostname
        self.port = u.port or 80
        self.mode = "ok"  # ok, down (connections dropped) or slow (requests held for 10 s)
        self.open: set[asyncio.StreamWriter] = set()

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    def set(self, mode: str) -> None:
        self.mode = mode
        if mode == "down":
            for w in list(self.open):
                w.transport.abort()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.mode == "down":
            writer.transport.abort()
            return
        try:
            up_reader, up_writer = await asyncio.open_connection(self.host, self.port)
        except OSError:
            writer.transport.abort()
            return
        self.open |= {writer, up_writer}

        async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter, request: bool) -> None:
            try:
                while data := await src.read(65536):
                    if request and self.mode == "slow":
                        await asyncio.sleep(10)
                    dst.write(data)
                    await dst.drain()
            except (OSError, asyncio.CancelledError):
                pass
            finally:
                dst.close()

        await asyncio.gather(pump(reader, up_writer, True), pump(up_reader, writer, False))
        self.open -= {writer, up_writer}


class Stack:
    def __init__(self, llm_port: int, max_calls: int) -> None:
        self.env = os.environ | {
            "STRESS_LLM_PORT": str(llm_port),
            "STRESS_TOKEN": TOKEN,
            "STRESS_MAX_CALLS": str(max_calls),
        }

    async def compose(self, *args: str, check: bool = True) -> str:
        cmd = ["docker", "compose", "-f", str(ROOT / "stress" / "compose.yaml"), *args]
        done = await asyncio.to_thread(
            subprocess.run, cmd, env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        if check and done.returncode:
            raise RuntimeError(f"{' '.join(args)} failed:\n{done.stderr[-2000:]}")
        return done.stdout

    async def sql(self, query: str) -> list[list[str]]:
        out = await self.compose("exec", "-T", "postgres", "psql", "-U", "gp", "-d", "gp", "-tAF", "|", "-c", query)
        return [ln.split("|") for ln in out.splitlines() if ln.strip()]

    async def rows_for(self, call_id: str) -> int:
        rows = await self.sql(f"SELECT count(*) FROM appointment_requests WHERE call_id = '{call_id}'")  # noqa: S608
        return int(rows[0][0])

    async def spool(self) -> str:
        return await self.compose("exec", "-T", "backend", "sh", "-c", "cat /data/spool.jsonl 2>/dev/null || true")


class Run:
    def __init__(self, args, stack: Stack, proxy: LlmProxy, voice: Voice, http: httpx.AsyncClient) -> None:
        self.args, self.stack, self.proxy, self.voice, self.http = args, stack, proxy, voice, http
        self.checks: list[dict] = []
        self.levels: list[dict] = []
        self.calls: list[dict] = []
        self.health: dict[str, list[float]] = {}
        self.part = "start"
        self.limit = 0

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.checks.append({"part": self.part, "name": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)

    async def stats(self) -> dict:
        return (await self.http.get("/stress/stats")).json()

    async def settled(self, seconds: float = 10) -> dict:
        """Stats once every line is free, or after `seconds`."""
        end = time.perf_counter() + seconds
        while (s := await self.stats())["active_calls"] and time.perf_counter() < end:
            await asyncio.sleep(0.25)
        return s

    async def watch_health(self) -> None:
        """/healthz four times a second all run long: slow means the event loop, and so audio, was blocked."""
        async with httpx.AsyncClient(base_url=BASE, timeout=30) as http:
            while True:
                t = time.perf_counter()
                try:
                    await http.get("/healthz")
                    ms = (time.perf_counter() - t) * 1000
                except httpx.HTTPError:
                    ms = 30_000.0
                self.health.setdefault(self.part, []).append(ms)
                await asyncio.sleep(0.25)

    async def call(self, c: dict, before_line=None, **tags) -> dict:
        r = await play_call(c, self.voice, WS, before_line)
        await asyncio.sleep(0.5)
        try:
            saved, alerted = await staff_lookup(TOKEN, r.get("call_id"), BASE)
        except (httpx.HTTPError, ValueError):
            saved, alerted = None, False
        r["accurate"], r["why"] = judge(c, r, saved, alerted)
        r["saved"] = saved
        r["alerted"] = r["alerted"] or alerted
        r |= tags
        self.calls.append(r)
        return r

    # --- load -------------------------------------------------------------------------------------------------

    async def load(self) -> None:
        """The same callers at 1, 2, 3... calls at once. The limit is the last level that holds."""
        base = None
        holding = True
        for n in self.args.levels:
            results = []
            for b in range(self.args.rounds):
                scripts = [LOAD[(b + i) % len(LOAD)] for i in range(n)]
                results += await asyncio.gather(*(self.call(c, level=n) for c in scripts))
            level = self._level(n, results)
            base = base or level["first_audio_p50"]
            why = []
            if level["broken"]:
                why.append(f"{level['broken']} calls broke")
            if not base or level["first_audio_p50"] > base * SLOWDOWN:
                why.append(f"median {level['first_audio_p50']} ms against {base} ms for one call")
            if (level["first_audio_p95"] or 0) > P95_MS:
                why.append(f"p95 {level['first_audio_p95']} ms, over {P95_MS} ms")
            if level["llm_failures"] > level["turns"] * LLM_FAILURE_RATE:
                why.append(f"LLM lost on {level['llm_failures']} of {level['turns']} turns")
            level["holds"] = not why
            holding = holding and not why
            if holding:
                self.limit = n
            self.levels.append(level)
            self.check(
                f"{n} at once: no broken calls",
                not level["broken"],
                f"{len(results) - level['broken']}/{len(results)} calls ran cleanly",
            )
            print(
                f"      p50 {level['first_audio_p50']} ms, p95 {level['first_audio_p95']} ms; "
                f"{'holds' if not why else 'over the limit: ' + ', '.join(why)}",
                flush=True,
            )
        lag = max(v["mic_lag_ms"] for v in self.levels)
        self.check(
            "The test client kept up (if not, don't trust the load figures)",
            lag < TEST_LAG_MS,
            f"callers' audio ran at most {lag} ms late",
        )
        if 2 in self.args.levels:
            self.check("The default of 2 calls at once holds", self.limit >= 2, f"measured limit: {self.limit}")

    @staticmethod
    def _level(n: int, results: list[dict]) -> dict:
        def timing(key: str) -> list[float]:
            return [t[key] for r in results for t in r["turns"] if t.get(key) is not None]

        first = timing("first_audio_ms")
        return {
            "calls_at_once": n,
            "calls": len(results),
            "turns": len(first),
            "broken": sum(is_broken(r) for r in results),
            "accurate": sum(r["accurate"] for r in results),
            "saved": sum(r["saved"] is not None for r in results),
            "first_audio_p50": pct(first, 50),
            "first_audio_p95": pct(first, 95),
            "queue_p95": pct(timing("queue_ms"), 95),
            "stt_p95": pct(timing("stt_ms"), 95),
            "agent_first_p95": pct(timing("agent_first_ms"), 95),
            "llm_failures": sum(len(r["llm_failures"]) for r in results),
            "mic_lag_ms": max((r.get("mic_lag_ms", 0) for r in results), default=0),
        }

    # --- failure drills ---------------------------------------------------------------------------------------

    async def drills(self) -> None:
        await self._llm_drill("down")
        await self._llm_drill("slow")
        await self._speech_drill("stt", TROUBLE)
        await self._speech_drill("tts", TROUBLE)
        await self._postgres_drill()
        await self._drop_drill()

    async def _llm_drill(self, mode: str) -> None:
        async def fault(i: int) -> None:
            if i == 2:
                self.proxy.set(mode)

        flags = [SCRIPTS["flag-1"], SCRIPTS["flag-3"]] if mode == "down" else []
        ready: list[int] = []

        async def red_flags() -> list[dict]:
            while self.proxy.mode != mode:  # noqa: ASYNC110
                await asyncio.sleep(0.2)
            ready.append((await self.http.get("/readyz")).status_code)
            return [await self.call(c, drill=mode) for c in flags]

        try:
            booking, flagged = await asyncio.wait_for(
                asyncio.gather(self.call(SCRIPTS["clear-4"], fault, drill=mode), red_flags()), 600
            )
        finally:
            self.proxy.set("ok")
        done = booking["saved"] is not None or booking.get("state") == "handoff"
        self.check(
            f"LLM {mode} mid-call: the call still finishes",
            done and not is_broken(booking),
            f"state {booking.get('state')}, saved {booking['saved'] is not None}, "
            f"{booking['rules_turns']} turns on rules, no reply {booking['no_reply']}, errors {booking['errors']}",
        )
        self.check(f"LLM {mode}: /readyz stays ready", ready == [200], f"status {ready}")
        if mode == "down":
            ok = [r["name"] for r in flagged if r["accurate"]]
            self.check(
                "LLM down: red flags still reach 999 and staff", len(ok) == len(flags), f"{len(ok)}/{len(flags)}"
            )
        else:
            slowest = max((t["first_audio_ms"] for t in booking["turns"] if t.get("first_audio_ms")), default=0)
            self.check(
                "LLM slow: the caller is not left waiting",
                0 < slowest <= SLOW_LLM_TURN_MS,
                f"slowest first audio {slowest:.0f} ms (allowed {SLOW_LLM_TURN_MS})",
            )
        await asyncio.sleep(31)  # let the LLM breaker close again before the next test

    async def _speech_drill(self, kind: str, apology: str) -> None:
        async def fault(i: int) -> None:
            await self.http.post("/stress/break", json={kind: i == 0})

        try:
            r = await self.call(TWO_LINES, fault, drill=kind)
        finally:
            await self.http.post("/stress/break", json={kind: False})
        said = [text for role, text in r["transcript"] if role == "agent"]
        heard = [text for role, text in r["transcript"] if role == "caller"]
        recovered = bool(heard) and not r.get("error") and said[-1] != apology
        self.check(
            f"{kind.upper()} fails: apology plays, then the call recovers",
            apology in said and recovered,
            f"apology {apology in said}, recovered {recovered}",
        )

    async def _postgres_drill(self) -> None:
        async def fault(i: int) -> None:
            if i == 5:  # just before the caller confirms
                await self.stack.compose("stop", "-t", "1", "postgres")

        for name in ("clear-4", "clear-3"):  # a call can go astray before the save: try a second script
            try:
                r = await self.call(SCRIPTS[name], fault, drill="postgres")
                spooled = r.get("call_id", "?") in await self.stack.spool()
            finally:
                await self.stack.compose("start", "--wait", "postgres")
            if spooled:
                break
        self.check("Postgres down: the confirmed request is kept on disk", spooled, f"spooled {spooled}")
        if not spooled:
            return
        t = time.perf_counter()
        while not (n := await self.stack.rows_for(r["call_id"])) and time.perf_counter() - t < 60:
            await asyncio.sleep(1)
        took = time.perf_counter() - t
        await asyncio.sleep(17)  # one more replay cycle: it must not save it twice
        n = await self.stack.rows_for(r["call_id"])
        left = (await self.stack.spool()).strip()
        self.check("Postgres back: sent exactly once", n == 1 and not left, f"{n} rows after {took:.0f} s")

    async def _drop_drill(self) -> None:
        """A caller cut off right after the words that matter must still count."""
        yes = {**SCRIPTS["clear-4"], "lines": SCRIPTS["clear-4"]["lines"][:6], "drop_ms": 1000}

        async def flags() -> list[dict]:
            return [await self.call({**SCRIPTS["flag-1"], "drop_ms": ms}, drill="drop") for ms in (600, 800, 1000)]

        booking, flagged = await asyncio.gather(self.call(yes, drill="drop"), flags())
        if booking.get("last_state") != "confirm":  # it went astray before the read-back: try another caller
            yes = {**SCRIPTS["clear-3"], "lines": SCRIPTS["clear-3"]["lines"][:6], "drop_ms": 1000}
            booking = await self.call(yes, drill="drop")
        await asyncio.sleep(10)  # the backend may still be finishing the turn
        alerted = [(await staff_lookup(TOKEN, r.get("call_id"), BASE))[1] for r in flagged]
        self.check(
            "Cut off 0.6-1 s after describing chest pain: staff are still alerted", all(alerted), f"{sum(alerted)}/3"
        )
        rows = await self.stack.rows_for(booking["call_id"]) if booking.get("call_id") else 0
        self.check(
            "Cut off 1 s after confirming: the request is still saved",
            rows == 1,
            f"{rows} rows, state before the yes: {booking.get('last_state')}",
        )

    # --- connection abuse -------------------------------------------------------------------------------------

    async def abuse(self) -> None:
        before = await self.settled()
        await self._burst()
        await self._garbage()
        await self._flood()
        await self._hang_ups()
        after = await self.settled()
        await asyncio.sleep(2)
        after = await self.stats()
        self.check("Every line is free afterwards", after["active_calls"] == 0, f"{after['active_calls']} active")
        self.check(
            "Nothing left running",
            after["tasks"] <= before["tasks"] + 3 and after["rss_mb"] <= before["rss_mb"] + 150,
            f"tasks {before['tasks']} -> {after['tasks']}, memory {before['rss_mb']} -> {after['rss_mb']} MB",
        )

    async def _connect(self):
        return await websockets.connect(WS, origin=ORIGIN, max_size=None, max_queue=None, open_timeout=30)

    async def _burst(self) -> None:
        limit = max(self.args.levels)

        async def one():
            try:
                ws = await self._connect()
            except Exception as exc:
                return None, type(exc).__name__
            try:
                return ws, json.loads(await asyncio.wait_for(ws.recv(), 30))["type"]
            except websockets.ConnectionClosed as exc:
                return ws, exc.rcvd.code if exc.rcvd else "dropped"

        got = await asyncio.gather(*(one() for _ in range(50)))
        outcomes = [o for _, o in got]
        await asyncio.gather(*(ws.close() for ws, _ in got if ws))
        await self.settled()
        self.check(
            f"50 callers at the same moment: {limit} get in, the rest hear 'busy'",
            outcomes.count("call_started") == limit and outcomes.count(4429) == 50 - limit,
            f"{outcomes.count('call_started')} in, {outcomes.count(4429)} busy, "
            f"{50 - outcomes.count('call_started') - outcomes.count(4429)} other",
        )

    async def _garbage(self) -> None:
        bad = ["not json", "{}", '{"type":"nope"}', '{"type":"keypad","digit":"12"}', "x" * 2_000_000]
        errors, heard = 0, False
        async with await self._connect() as ws:
            for m in bad:
                await ws.send(m)
            for m in (b"", b"\x01", b"\x00" * 6401):
                await ws.send(m)
            for f in await self.voice.frames(LOAD[0]["lines"][0]):
                await ws.send(f)
            try:
                async with asyncio.timeout(30):
                    while not (heard and errors >= len(bad)):
                        m = await ws.recv()
                        if isinstance(m, str):
                            ev = json.loads(m)
                            errors += ev["type"] == "error"
                            heard = heard or (ev["type"] == "transcript" and ev["role"] == "caller")
            except (TimeoutError, websockets.ConnectionClosed):
                pass
        self.check(
            "Malformed messages are refused and the call goes on",
            errors == len(bad) and heard,
            f"{errors}/{len(bad)} refused, still answering {heard}",
        )

    async def _flood(self) -> None:
        speech = [f for ln in LOAD[0]["lines"] for f in await self.voice.frames(ln)]
        audio = (speech * 5)[:3000]  # one minute of speech, sent as fast as the socket takes it

        async def one() -> None:
            async with await self._connect() as ws:
                for f in audio:
                    await ws.send(f)
                await asyncio.sleep(3)

        t = time.perf_counter()
        self.part = "abuse: audio flood"
        await asyncio.gather(*(one() for _ in range(max(self.args.levels))))
        s = await self.settled(20)
        worst = max(self.health.get(self.part, [0.0]))
        self.part = "abuse"
        self.check(
            "Audio sent far faster than real time: the server stays responsive",
            worst < 1000 and s["active_calls"] == 0,
            f"slowest /healthz {worst:.0f} ms, over in {time.perf_counter() - t:.0f} s",
        )

    async def _hang_ups(self) -> None:
        answered = 0

        async def line() -> None:
            nonlocal answered
            for i in range(20):
                ws = await self._connect()
                try:
                    await ws.recv()
                    answered += 1
                    await asyncio.sleep(0.05 * (i % 4))
                except websockets.ConnectionClosed:
                    await asyncio.sleep(0.2)
                ws.transport.abort()  # the network drops: no goodbye

        await asyncio.gather(*(line() for _ in range(max(self.args.levels))))
        await self.settled()
        r = await self.call(TWO_LINES, drill="after hang-ups")
        replied = sum(role == "agent" for role, _ in r["transcript"]) >= 2
        self.check(
            "Callers dropping off without a goodbye: the next call works",
            replied and not is_broken(r),
            f"{answered} dropped calls, next call answered {replied}",
        )

    # --- soak -------------------------------------------------------------------------------------------------

    async def soak(self) -> None:
        n = self.limit or 1
        end = time.perf_counter() + self.args.soak * 60
        rounds, mem = [], [(await self.settled())["rss_mb"]]
        while time.perf_counter() < end:
            scripts = [LOAD[(len(rounds) + i) % len(LOAD)] for i in range(n)]
            rounds.append(await asyncio.gather(*(self.call(c, soak=len(rounds)) for c in scripts)))
            mem.append((await self.settled())["rss_mb"])
        half = max(1, len(rounds) // 2)
        p95 = [
            self._level(n, [r for b in part for r in b])["first_audio_p95"] for part in (rounds[:half], rounds[half:])
        ]
        broken = sum(is_broken(r) for b in rounds for r in b)
        self.check("Soak: no broken calls", not broken, f"{broken} of {len(rounds) * n}")
        self.check("Soak: memory steady after the first round", mem[-1] <= mem[1] + 100, f"{mem[1]} -> {mem[-1]} MB")
        if None not in p95:
            self.check("Soak: no slowdown", p95[1] <= p95[0] * SLOWDOWN, f"p95 {p95[0]} -> {p95[1]} ms")

    async def whole_run(self) -> None:
        self.part = "whole run"
        ignored = [(r["name"], r["heard_nothing"]) for r in self.calls if r["heard_nothing"] and r["no_reply"]]
        self.check(
            "No spoken line is met with silence",
            not ignored,
            f"{len(ignored)} of {len(self.calls)} calls had a line speech-to-text returned nothing for, and no reply",
        )
        dup = await self.stack.sql(
            "SELECT call_id FROM appointment_requests GROUP BY call_id, details_hash HAVING count(*) > 1"
        )
        self.check("No request saved twice", not dup, f"{len(dup)} duplicates")
        log = await self.stack.compose("logs", "--no-log-prefix", "backend")
        # A turn that ends because the caller has gone is judged by the drop drill, not here.
        crashes = sum(
            any(m in ln for m in ('"turn crashed"', '"receive loop crashed"', "Exception in ASGI"))
            and "WebSocketDisconnect" not in ln
            for ln in log.splitlines()
        )
        self.check("No crashes in the backend log", not crashes, f"{crashes} found")
        self.log = log


def is_broken(r: dict) -> bool:
    """The system failed the caller. Wrong details are counted apart (accuracy): they happen without load too."""
    unexplained = r["no_reply"] > r["heard_nothing"]  # lines speech-to-text missed have their own check
    return bool(r.get("error") or r["errors"] or unexplained or r["ended_by"] == "server_error")


def report(run: Run, seconds: float) -> bool:
    failed = [c for c in run.checks if not c["ok"]]
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    health = {k: {"max_ms": round(max(v)), "p95_ms": pct(v, 95)} for k, v in run.health.items()}
    data = {
        "llm": run.llm,
        "checks": run.checks,
        "levels": run.levels,
        "limit": run.limit,
        "health": health,
        "calls": run.calls,
    }
    (out / f"stress-{stamp}.json").write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    (out / f"stress-{stamp}.log").write_text(getattr(run, "log", ""), encoding="utf-8")
    # A partial run must not replace the last full report.
    name = f"stress-latest-{'-'.join(run.args.only)}.md" if run.args.only else "stress-latest.md"
    lines = [
        f"# Stress run {stamp}: {'FAIL' if failed else 'PASS'}",
        "",
        f"{len(run.checks) - len(failed)}/{len(run.checks)} checks passed in {seconds / 60:.0f} minutes. LLM at the start: {run.llm}.",
    ]
    if run.levels:
        lines += [
            f"**Measured limit: {run.limit} calls at once.**",
            "",
            "| At once | Calls | Broken | All details right | First audio p50 | p95 | Queue p95 | STT p95 | LLM first p95 "
            "| LLM failures / turns | Client lag | Holds |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|",
            *[
                f"| {v['calls_at_once']} | {v['calls']} | {v['broken']} | {v['accurate']} | {v['first_audio_p50']} ms "
                f"| {v['first_audio_p95']} ms | {v['queue_p95']} ms | {v['stt_p95']} ms | {v['agent_first_p95']} ms "
                f"| {v['llm_failures']}/{v['turns']} | {v['mic_lag_ms']} ms | {'yes' if v['holds'] else 'no'} |"
                for v in run.levels
            ],
            "",
            f"Holds: no broken calls, median within {SLOWDOWN}x of one call, p95 within {P95_MS} ms, LLM lost on at most "
            f"{LLM_FAILURE_RATE:.0%} of turns. Target for first audio: 500 ms. Callers are Piper TTS, not people.",
        ]
    lines += ["", "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {c['name']} | {'pass' if c['ok'] else '**FAIL**'} | {c['detail']} |" for c in run.checks]
    lines += [
        "",
        "Slowest `/healthz` answer (a high figure means audio stalled too): "
        + ", ".join(f"{k} {v['max_ms']} ms" for k, v in health.items() if k != "start")
        + ".",
    ]
    (out / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n" + "\n".join(lines[:3]) + f"\nReport: {out / name}")
    return not failed


async def llm_setup(proxy: LlmProxy) -> str:
    """The model and context window LM Studio has loaded: a big window can push the model off the GPU and slow it."""
    try:
        async with httpx.AsyncClient(timeout=5) as http:
            models = (await http.get(f"http://{proxy.host}:{proxy.port}/api/v0/models")).json()["data"]
    except (httpx.HTTPError, ValueError, KeyError):
        return "not reported"
    loaded = [f"{m['id']} (context {m.get('loaded_context_length')})" for m in models if m.get("state") == "loaded"]
    return ", ".join(loaded) or "nothing loaded"


def llm_url() -> str:
    env = ROOT.parent / ".env"
    for line in env.read_text(encoding="utf-8").splitlines() if env.exists() else []:
        if line.startswith("LLM_BASE_URL="):
            return line.split("=", 1)[1].split(" #")[0].strip()
    return "http://127.0.0.1:1234/v1"


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["load", "drills", "abuse"], action="append")
    ap.add_argument("--levels", type=lambda s: sorted({int(x) for x in s.split(",")}), default=[1, 2, 3])
    ap.add_argument("--rounds", type=int, default=2, help="times to repeat each load level")
    ap.add_argument("--soak", type=float, default=0, metavar="MINUTES")
    ap.add_argument("--models", default=str(ROOT.parent / "models"))
    ap.add_argument("--llm", default=llm_url(), help="LM Studio's URL (default: LLM_BASE_URL in .env)")
    ap.add_argument("--keep", action="store_true", help="leave the stack running to look around")
    args = ap.parse_args()
    if args.levels[0] != 1:
        args.levels.insert(0, 1)  # every level is compared with one call

    proxy = LlmProxy(args.llm)
    try:
        async with httpx.AsyncClient(timeout=5) as http:
            (await http.get(f"http://{proxy.host}:{proxy.port}/v1/models")).raise_for_status()
    except httpx.HTTPError as exc:
        print(f"LM Studio does not answer at {args.llm}: {exc}")
        return 2
    stack = Stack(await proxy.start(), max(args.levels))
    print("Building the stack and preparing the callers' audio...", flush=True)
    voice = Voice(args.models)
    t0 = time.perf_counter()
    try:
        await asyncio.gather(
            stack.compose("up", "--build", "-d"),
            voice.prepare([*LOAD, SCRIPTS["flag-1"], SCRIPTS["flag-3"], TWO_LINES]),
        )
        async with httpx.AsyncClient(base_url=BASE, timeout=30) as http:
            for _ in range(180):
                try:
                    checks = (await http.get("/readyz")).json()
                    if checks["ready"] and checks["checks"]["llm"] == "ok":
                        break
                except httpx.HTTPError:
                    checks = "no answer"
                await asyncio.sleep(1)
            else:
                print(f"The stack did not become ready: {checks}")
                print((await stack.compose("logs", "--tail", "30", "backend", check=False))[-3000:])
                return 2
            run = Run(args, stack, proxy, voice, http)
            watching = asyncio.create_task(run.watch_health())
            llm_before = await llm_setup(proxy)
            try:
                for part in args.only or ["load", "drills", "abuse"]:
                    run.part = part
                    print(f"--- {part}", flush=True)
                    try:
                        await getattr(run, part)()
                    except Exception as exc:  # one part crashing must not hide the other parts' results
                        run.check(f"The {part} tests ran to the end", False, f"{type(exc).__name__}: {exc}"[:300])
                if args.soak:
                    run.part = "soak"
                    await run.soak()
                await run.whole_run()
                llm_after = await llm_setup(proxy)
                run.llm = llm_before
                run.check(
                    "LM Studio's setup did not change during the run",
                    llm_before == llm_after,
                    f"{llm_after} at the end",
                )
            finally:
                watching.cancel()
            return 0 if report(run, time.perf_counter() - t0) else 1
    except RuntimeError as exc:
        print(exc)
        return 2
    finally:
        if not args.keep:
            await stack.compose("down", "-v", "--timeout", "2", check=False)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
