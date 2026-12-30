"""One live call: audio in -> VAD -> STT -> agent -> TTS -> audio out, with per-stage timings.

Turns run in their own task so the receive loop keeps reading audio. Barge-in: once the caller has been speaking
for BARGE_IN_S while the agent is talking or still working on a reply, the browser is told to stop playback.
If the reply hasn't started, it is cancelled. If it has, the rest of it is muted but the turn finishes, because
the LLM writes its action after its words and cancelling could lose a request being sent.
An error never becomes silence: it is reported to the browser (and spoken from phase 5).
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator

from fastapi import WebSocket
from pydantic import TypeAdapter, ValidationError
from starlette.websockets import WebSocketDisconnect

from app.agent.agent import Agent
from app.agent.state import Action, Call, Emergency, EndCall, Handoff, Say, Submit
from app.agent.wording import TROUBLE
from app.core import devtrace
from app.core.devtrace import trace
from app.core.exceptions import AppError, IdempotencyConflict, StorageUnavailable
from app.providers.speech import SttProvider, TtsProvider, Vad
from app.providers.tts.cached import sentences
from app.schemas.ws import (
    CallEnded,
    CallStarted,
    ClientMessage,
    DevEvent,
    ErrorEvent,
    Hangup,
    StateEvent,
    StopAudio,
    TranscriptEvent,
)
from app.services.metrics import LatencyStats
from app.services.requests import RequestService
from app.services.staff import StaffService
from app.voice.audio import floats_to_pcm16, pcm16_to_floats

log = logging.getLogger(__name__)

_client_message: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)
OUT_CHUNK_BYTES = 8_820  # 200 ms at 22.05 kHz
IN_RATE = 16_000
BARGE_IN_S = 0.6  # caller speech this long while the agent is busy interrupts it (0.4 s fired on breaths and echo)


async def _prepend(head: Action | None, rest: AsyncIterator[Action]) -> AsyncIterator[Action]:
    if head is None:
        return
    yield head
    async for item in rest:
        yield item


def _ms(start: float, end: float) -> float:
    return round((end - start) * 1000, 1)


class CallSession:
    def __init__(
        self,
        ws: WebSocket,
        call_id: str,
        vad: Vad,
        stt: SttProvider,
        tts: TtsProvider,
        agent: Agent,
        requests: RequestService,
        dev: bool = False,
        staff: StaffService | None = None,
        metrics: LatencyStats | None = None,
    ) -> None:
        self.ws = ws
        self.call_id = call_id
        self.vad = vad
        self.stt = stt
        self.tts = tts
        self.agent = agent
        self.requests = requests
        self.staff = staff
        self.metrics = metrics
        self.call = Call()
        self._submitted = 0
        self._segments: asyncio.Queue[tuple[list[float], float]] = asyncio.Queue()  # caller speech from the VAD
        self._first_audio_at: float | None = None
        self._gap_ms = 0.0  # silence the caller heard inside this turn's reply, waiting for its next words
        self._playing_until = 0.0  # perf_counter time the browser finishes playing queued audio
        self._end = False  # the agent ended the call: hang up once its last words have played
        self._end_reason = "client_disconnected"  # why the call ended, for the logs
        self._current: asyncio.Task | None = None  # the turn in progress, cancelled on barge-in
        self._committing = False  # saving the request: never cancelled
        self._replying = False  # the agent has started speaking this turn's reply (not just a filler word)
        self._muted = False  # interrupted mid-reply: say nothing more this turn
        self._speech_since: float | None = None  # when the caller's current speech started
        self._barged = False  # this stretch of caller speech already interrupted the agent
        self._interrupted = False  # the agent was cut off and hasn't spoken since: owe the caller a reply
        self.dev = dev
        self._started = time.perf_counter()
        self._dev_out: asyncio.Queue[DevEvent] = asyncio.Queue()

    async def run(self) -> None:
        await self._send(CallStarted(call_id=self.call_id, sample_rate=self.tts.sample_rate))
        log.info("call started", extra={"call_id": self.call_id})
        if self.dev:  # set before the tasks start, so they inherit it
            devtrace.set_sink(self._dev_sink)
            trace("call", "call started", call_id=self.call_id, dev_mode=True)
        tasks = [asyncio.create_task(self._turns())]
        if self.dev:
            tasks.append(asyncio.create_task(self._send_dev()))
        try:
            await self._receive()
        except Exception:
            self._end_reason = "server_error"
            log.exception("receive loop crashed", extra={"call_id": self.call_id})
            await self._close("server_error", code=1011)
        finally:
            for task in tasks:
                task.cancel()
            log.info(
                "call ended",
                extra={"call_id": self.call_id, "state": self.call.state.value, "end_reason": self._end_reason},
            )

    async def _receive(self) -> None:
        while True:
            try:
                msg = await self.ws.receive()
            except WebSocketDisconnect:
                return
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes"):
                segments = self.vad.accept(pcm16_to_floats(msg["bytes"]))
                await self._watch_speech()
                for segment in segments:
                    trace("speech", "caller stopped speaking", seconds=round(len(segment) / IN_RATE, 2))
                    self._segments.put_nowait((segment, time.perf_counter()))
            elif msg.get("text"):
                try:
                    parsed = _client_message.validate_json(msg["text"])
                except ValidationError:
                    await self._send_error("validation_failed", "Unknown message.")
                    continue
                if isinstance(parsed, Hangup):
                    self._end_reason = "caller_hung_up"
                    await self.ws.close()
                    return

    async def _watch_speech(self) -> None:
        now = time.perf_counter()
        if not self.vad.speech_active:
            self._speech_since, self._barged = None, False
            return
        if self._speech_since is None:
            self._speech_since = now
        busy = now < self._playing_until or (self._current is not None and not self._current.done())
        if busy and not self._barged and now - self._speech_since >= BARGE_IN_S:
            self._barged = True
            await self._barge_in()

    async def _barge_in(self) -> None:
        """The caller talked over the agent: stop its audio and drop the reply in progress."""
        await self._send(StopAudio(call_id=self.call_id))
        self._playing_until = time.perf_counter()
        running = self._current is not None and not self._current.done()
        cancelled = running and not self._replying and not self._committing
        if cancelled:
            self._current.cancel()
        elif running:
            self._muted = True
        if running:
            self.call.history.append(
                ("event", "The caller spoke over you, so they did not hear all of your last reply.")
            )
        self._interrupted = True
        log.info("barge-in", extra={"call_id": self.call_id, "reply_cancelled": cancelled, "muted": self._muted})
        trace("call", "caller interrupted: audio stopped", reply_cancelled=cancelled, rest_of_reply_muted=self._muted)

    async def _turns(self) -> None:
        await self._guarded(self._act(self.agent.start(self.call)))
        while not self._end:
            segment, speech_end = await self._segments.get()
            self._current = asyncio.create_task(self._guarded(self._turn(segment, speech_end)))
            await asyncio.wait({self._current})  # returns, without raising, when a barge-in cancels it
        await asyncio.sleep(max(0.0, self._playing_until - time.perf_counter()) + 0.5)
        reason = "transferred" if self.call.state.value == "handoff" else "agent_ended"
        log.info("agent ended the call", extra={"call_id": self.call_id, "end_reason": reason})
        trace("call", f"backend closing the call: {reason}")
        self._end_reason = reason
        await self._close(reason)

    async def _close(self, reason: str, code: int = 1000) -> None:
        try:
            await self._send(CallEnded(call_id=self.call_id, reason=reason))
            await self.ws.close(code=code)
        except Exception:  # already gone
            log.debug("close failed", extra={"call_id": self.call_id})

    async def _guarded(self, work) -> None:
        """A failed turn is never silence: the caller hears a cached apology (phase 5)."""
        try:
            await work
        except AppError as exc:
            log.warning("turn failed", extra={"call_id": self.call_id, "code": exc.code})
            await self._send_error(exc.code, exc.message)
            await self._say_quietly(TROUBLE)
        except Exception:
            log.exception("turn crashed", extra={"call_id": self.call_id})
            await self._send_error("internal_error", "Something went wrong.")
            await self._say_quietly(TROUBLE)

    async def _say_quietly(self, text: str) -> None:
        try:
            await self._speak(Say(text))
        except Exception:  # even the cached audio failed, or the socket is gone
            log.warning("could not speak the apology", extra={"call_id": self.call_id})

    async def _turn(self, segment: list[float], speech_end: float) -> None:
        t0 = time.perf_counter()
        try:
            text = await self.stt.transcribe(segment)
        except AppError as exc:
            log.warning("stt failed", extra={"call_id": self.call_id, "code": exc.code})
            trace("stt", f"failed: {exc.code}: the LLM asks again")
            await self._note(
                "The caller answered, but you couldn't make out the words. Say you didn't catch that and ask again."
            )
            return
        t1 = time.perf_counter()
        trace("stt", f"heard: {text!r}" if text else "heard nothing", ms=_ms(t0, t1))
        if self._interrupted and not text:
            # A breath, noise or echo cut the agent off: don't leave the caller in silence.
            trace("call", "interruption had no words: the LLM carries on")
            await self._note("It was only a noise, not words. Carry on from where you were cut off.")
            return
        if not text:
            if len(segment) >= IN_RATE:  # a second or more was speech, not a click: don't leave them in silence
                await self._note(
                    "The caller answered, but you couldn't make out the words. Say you didn't catch that and ask again."
                )
            return
        self._interrupted = False
        await self._send(TranscriptEvent(call_id=self.call_id, role="caller", text=text))
        self._first_audio_at = None
        self._gap_ms = 0.0
        self._replying = self._muted = False
        actions = self.agent.respond(self.call, text)
        head = await anext(actions, None)
        t2 = time.perf_counter()
        tts_ms = await self._act(_prepend(head, actions))
        timings = {
            "speech_s": round(len(segment) / IN_RATE, 2),
            "queue_ms": _ms(speech_end, t0),
            "stt_ms": _ms(t0, t1),
            "agent_first_ms": _ms(t1, t2),
            "tts_ms": tts_ms,
            "gap_ms": round(self._gap_ms, 1),
            "first_audio_ms": _ms(speech_end, self._first_audio_at) if self._first_audio_at else None,
            "turn_done_ms": _ms(speech_end, time.perf_counter()),
        }
        log.info("turn", extra={"call_id": self.call_id, **timings})
        if self.metrics:
            self.metrics.add(timings)
        trace("call", "turn done", **timings)

    async def _note(self, event: str) -> None:
        self._interrupted = self._replying = self._muted = False
        await self._act(self.agent.note(self.call, event))

    async def _act(self, actions: AsyncIterator[Action]) -> float:
        """Carry out the agent's actions as they arrive. Returns time spent in TTS (ms)."""
        tts_ms = await self._act_inner(actions)
        await self._send(
            StateEvent(call_id=self.call_id, state=self.call.state.value, details=self.call.details.as_strings())
        )
        return tts_ms

    async def _do(self, action: Action) -> float:
        if isinstance(action, Say):
            if self._muted:
                trace("call", f"muted after interruption: {action.text!r}")
                return 0.0
            self._replying = True
            return await self._speak(action)
        if isinstance(action, Submit):
            self._committing = True  # a barge-in must not cancel the save half-way
            try:
                return await self._act_inner(self._submit(action))
            finally:
                self._committing = False
        if isinstance(action, EndCall):
            self._end = True
            trace("call", "agent will hang up after its last words")
        if isinstance(action, Emergency):
            log.warning("emergency", extra={"call_id": self.call_id, "category": action.category})
            if self.staff:
                await self.staff.record(self.call_id, "alert", action.category)
                trace("call", f"staff alerted: {action.category}")
        elif isinstance(action, Handoff):
            log.info("handoff", extra={"call_id": self.call_id, "handoff_reason": action.reason})
            if self.staff:
                await self.staff.record(self.call_id, "handoff", action.reason)
                trace("call", f"handoff shown on the staff screen: {action.reason}")
        return 0.0

    async def _act_inner(self, actions: AsyncIterator[Action]) -> float:
        tts_ms = 0.0
        async for action in actions:
            tts_ms += await self._do(action)
        return tts_ms

    async def _submit(self, action: Submit) -> AsyncIterator[Action]:
        self._submitted += 1
        t = time.perf_counter()
        trace("db", "INSERT appointment_requests", **action.details.as_strings())
        try:
            result = await self.requests.save(self.call_id, self._submitted, action.details)
        except (StorageUnavailable, IdempotencyConflict) as exc:
            # shortcut: phase 5 saves to a local file and retries instead of handing off.
            log.error("request not saved", extra={"call_id": self.call_id, "code": exc.code})
            trace("db", f"save failed: {exc.code}", ms=_ms(t, time.perf_counter()))
            ok = False
        else:
            log.info("request saved", extra={"call_id": self.call_id, "request_id": result.request_id})
            if result.spooled:
                trace("db", "Postgres down: saved to the local spool file, sent when it is back")
            else:
                trace("db", "request saved", row_id=result.request_id, ms=_ms(t, time.perf_counter()))
            if self.staff:
                self.staff.request_saved(result.request_id, self.call_id, result.spooled)
            ok = True
        async for a in self.agent.submitted(self.call, ok=ok):
            yield a

    async def _speak(self, say: Say) -> float:
        """Speak sentence by sentence, so the first audio leaves before the whole reply is synthesised."""
        tts_ms = 0.0
        shown = False
        for sentence in sentences(say.text):
            t = time.perf_counter()
            try:
                audio = await self.tts.synthesize(sentence)
            except AppError as exc:
                # Fixed phrases were recorded at startup, so a cached apology still plays when TTS is down.
                log.warning("tts failed", extra={"call_id": self.call_id, "code": exc.code})
                trace("tts", f"failed: {exc.code}: playing the recorded apology")
                if sentence == TROUBLE:
                    raise
                await self._speak(Say(TROUBLE))
                return tts_ms
            tts_ms += _ms(t, time.perf_counter())
            trace("tts", f"speak: {sentence!r}", ms=_ms(t, time.perf_counter()))
            pcm = floats_to_pcm16(audio.samples)
            if not shown:  # with its audio, not before: words on screen ahead of the voice look like a stall
                await self._send(TranscriptEvent(call_id=self.call_id, role="agent", text=say.text))
                shown = True
            if self._first_audio_at is not None:
                self._gap_ms += max(0.0, _ms(self._playing_until, time.perf_counter()))
            for i in range(0, len(pcm), OUT_CHUNK_BYTES):
                await self.ws.send_bytes(pcm[i : i + OUT_CHUNK_BYTES])
                if self._first_audio_at is None:
                    self._first_audio_at = time.perf_counter()
            # The browser queues clips back to back: playback ends one clip-length after the queue drains.
            now = time.perf_counter()
            self._playing_until = max(now, self._playing_until) + len(audio.samples) / audio.sample_rate
        return tts_ms

    async def _send(
        self, event: CallStarted | TranscriptEvent | StateEvent | StopAudio | ErrorEvent | DevEvent
    ) -> None:
        await self.ws.send_text(event.model_dump_json())

    def _dev_sink(self, kind: str, message: str, data: dict) -> None:
        t_ms = round((time.perf_counter() - self._started) * 1000)
        safe = {k: v if isinstance(v, (int, float, bool, type(None))) else str(v) for k, v in data.items()}
        self._dev_out.put_nowait(DevEvent(call_id=self.call_id, t_ms=t_ms, kind=kind, message=message, data=safe))

    async def _send_dev(self) -> None:
        while True:
            event = await self._dev_out.get()
            try:
                await self._send(event)
            except Exception:  # the socket is closing
                return

    async def _send_error(self, code: str, message: str) -> None:
        try:
            await self._send(ErrorEvent(call_id=self.call_id, code=code, message=message))
        except Exception:  # the socket may already be gone
            log.debug("could not send error", extra={"call_id": self.call_id})
