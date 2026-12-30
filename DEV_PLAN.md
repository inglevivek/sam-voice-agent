# Dev plan: GP voice receptionist

Dec 22, 2026 · revision 2

> **This is the original plan, kept as a record.** The agent, latency figures and LLM choice have changed since. For the current design, see [docs/PROJECT_GUIDE.md](docs/PROJECT_GUIDE.md).

Build one complete appointment call first, then make it safe, then make it hard to break. Phases 0–4 give a working demo. Phases 5–7 add the evidence that it holds up.

## Decisions since revision 2

- Phase 1: Pipecat dropped; a small hand-written pipeline instead.
- Latency target: **at most 500 ms from end of speech (VAD decision) to first reply audio**. Met by: cached audio for every fixed sentence, speaking the LLM's reply sentence by sentence as it streams, Parakeet on 8 threads, and a cached "Okay." when the LLM has produced no sentence within 0.3 s (`BACKCHANNEL_AFTER_S`). Decision (2026-12-23): keep "Okay." on every LLM turn, even though it repeats, rather than accept ~0.8 s of silence. Measured on a spoken call with the LLM agent: first audio 414–596 ms; the LLM's first sentence lands 0.7–0.9 s after end of speech. The VAD's 600 ms silence wait comes before this and is not counted.
- Agent is a tool-using LLM agent (revised 2026-12-23 after real calls felt scripted: a guard silently dropped name corrections and rejected non-UK numbers). The LLM (Qwen 3 4B, temperature 0.1) runs the whole conversation in its own words. Each step it streams one JSON object: `say` first (spoken sentence by sentence as it arrives), then `update_details` (all four fields; fill any the caller gave or corrected) and one `action`: none, submit_request, transfer_to_staff or end_call. Code runs these as tools and feeds results back to the LLM; a refused tool gets one retry with the reason. Code keeps three guarantees: red flags and the 999 message before the LLM (the LLM then stays on the line to urge 999); submit only after the caller says yes to a read-back that contained every current detail and was heard in full (R3; if the LLM skips the read-back, code reads back in fixed words); a phone number must be digits the caller said. Any country's phone number is accepted. R10 relaxed: the LLM may phrase the approved practice facts, which are in its prompt, and declines anything else. Native LM Studio tool calls were tried and rejected: with Qwen3-4B the call arrives alone after ~1 s with nothing to say, so every turn would need a second LLM call. One tool call per list item was also rejected: the 4B model recorded one field a turn and repeated its last call. Spoken numbers become digits and spelled letters become words before the LLM sees them; long digit runs are spoken digit by digit. After the save a fixed line asks if there is anything else; the agent hangs up after its goodbye. Rules-only intake (`agent/fallback.py`) runs only when the LLM is down or returns something unusable (R9). Known issue: the 4B model recaps details while still collecting.
- Phase 3: Postgres instead of MySQL. `INSERT ... ON CONFLICT DO NOTHING` claims a request key in one statement, schema changes are transactional, and the driver needs no extra auth packages.

## What changed in revision 2

- `/readyz` no longer waits on LM Studio. The LLM being down is "degraded", not "not ready" (R9).
- The duplicate-request key is defined: derived from the call, claimed by insert, checked against the payload (R8).
- An interrupted read-back no longer counts as confirmed (R3).
- Red-flag rules and the 999 message move to Phase 2. Negation never suppresses an alert.
- Personal data stays out of the logs from Phase 0. The staff screen needs a token. The fallback file lives on a volume.
- New contracts: `LlmDecision`, the WebSocket message format and the audio format.
- `ConfirmationRequired` is now a call state, not an exception. HTTP codes apply to staff routes only.
- Voice activity detection is named (Silero VAD through sherpa-onnx). The context budget for the 4K window is planned.
- Cut: `AzureOpenAiProvider`. The staff screen uses server-sent events instead of a second WebSocket.

## Setup

Three containers run in Docker Compose. LM Studio runs directly on Windows so it can use the GPU.

| Part | Choice | Runs on |
|---|---|---|
| UI and staff screen | Next.js | Docker |
| Backend | One Python app, FastAPI | Docker |
| Voice pipeline | Small hand-written pipeline (`voice/call_session.py`); Pipecat dropped in phase 1 | Inside the backend |
| Audio connection | WebSocket | Browser to backend |
| Staff updates | Server-sent events | Backend to browser |
| Voice activity detection | Silero VAD via sherpa-onnx | CPU, inside the backend |
| Speech to text | Parakeet TDT 0.6B v2 int8 via sherpa-onnx | CPU, inside the backend |
| Text to speech | Piper, British voice, via sherpa-onnx | CPU, inside the backend |
| Language model | qwen/qwen3-4b-2507, 4-bit, about 4K context | GPU, LM Studio |
| Database | Postgres 16 (switched from MySQL in phase 3) | Docker |

- Pin `sherpa-onnx<2`. Piper voices produced no audio on 2.0.4, because that version no longer turns text into phonemes itself.
- The backend reaches LM Studio at `http://host.docker.internal:1234`. Set this as `LLM_BASE_URL` in `compose.yaml`.
- Mount a named volume for the fallback request file and the downloaded models.

## Code structure

```
gp-voice-agent/
  backend/app/
    main.py          app setup: middleware, routes, error handlers
    core/            config, exceptions, error handlers, logging (with redaction)
    middleware/      request ID, access log and timing
    routes/          calls (WebSocket), staff (REST + SSE), health
    services/        request, handoff, alert, knowledge
    repositories/    request, handoff, alert, FAQ
    models/          database tables
    schemas/         request and response shapes, WebSocket messages
    providers/
      llm/           base, lm_studio, fake, resilient
      stt/           base, parakeet, fake
      tts/           base, piper, fake
      vad/           base, silero, fake
    agent/           call states, tools, policy guard, context builder
    voice/           turn manager, call session
    safety/          red-flag rules, fixed 999 message
  backend/tests/
  web/               call page, staff screen
  evals/             call scripts, audio, results
  compose.yaml
```

## Layers

Calls go one way: route or agent tool → service → repository → Postgres.

| Layer | Does | Must not |
|---|---|---|
| Route | Checks input, calls one service, returns a response | Hold business rules or run queries |
| Agent tool | Calls a service after the policy guard allows it | Call a repository or route |
| Service | Holds business rules and controls the transaction | Know about HTTP, WebSocket or SQL |
| Repository | Reads and writes one kind of record | Make business decisions or commit |

- `agent/` takes text and returns actions. It never imports from `voice/`, so whole calls can be tested as text.
- `safety/` makes no network or model calls.

## Contracts

Define these before the code that uses them. The call page, staff screen and eval runner all depend on them.

### Model providers

The agent depends on `LlmProvider`, never on LM Studio directly. `LLM_PROVIDER` in the config picks which one to use.

```python
class LlmProvider(Protocol):
    async def decide(self, messages: list[Message], schema: DecisionSchema) -> LlmDecision: ...
    def stream_answer(self, messages: list[Message]) -> AsyncIterator[str]: ...  # must stop cleanly when cancelled
    async def health(self) -> bool: ...

LlmDecision = ToolCall | Say | NoAction  # tagged by a "kind" field
```

- `decide` asks LM Studio for JSON that matches a schema (`response_format: json_schema`), not free tool calls. The schema lists only the current state's tools. A small model follows a fixed schema more reliably, so `InvalidModelOutput` is rarer.
- `stream_answer` is cancelled on barge-in. The provider closes the HTTP stream when the iterator is closed.

| Provider | Used for |
|---|---|
| LmStudioProvider | Local runs and the demo |
| FakeLlmProvider | Tests, including slow, broken and wrong replies |
| ResilientLlmProvider | Wraps either one with a timeout and a pause after repeated failures |

Each provider turns its own errors into the app's exceptions, so no LM Studio or HTTP client error reaches the agent. STT, TTS and VAD follow the same pattern.

### Context budget (the model server's window)

Revised 2026-12-24: the app no longer assumes 4K. It asks the provider for the loaded window (LM Studio's `/api/v0`, `loaded_context_length`), keeps 400 tokens for the reply, and drops the oldest messages only when the conversation would not fit. If the server doesn't report a window, the whole conversation is sent. The original 4K plan follows.


The context builder in `agent/` assembles each prompt from:

- a short system prompt for the current state only;
- the current state's tools (schema), never all of them;
- the captured details so far, as a compact summary;
- the last 4 turns of the transcript;
- at most one approved FAQ answer, picked by rules.

The test suite asserts the built prompt stays under 3,000 tokens, leaving room for the reply.

### WebSocket call protocol

- Path: `/ws/calls`. The route checks the `Origin` header itself, because CORS doesn't protect WebSockets.
- Browser to backend, binary frames: PCM16, mono, 16 kHz, 20 ms per frame (640 bytes). The browser resamples. Echo cancellation, noise suppression and auto gain are on in `getUserMedia`.
- Browser to backend, JSON: `{"type": "keypad", "digit": "1"}`, `{"type": "hangup"}`.
- Backend to browser, binary frames: TTS audio, PCM16, mono, 22.05 kHz (Piper's native rate).
- Backend to browser, JSON, every message has `type` and `call_id`:
  - `transcript`: `{ role: "caller" | "agent", text, final: bool }`
  - `state`: `{ state: "collect" | "confirm" | "submit" | "close" | "handoff" | "emergency", details }`
  - `stop_audio`: the browser drops queued audio at once (barge-in)
  - `error`: `{ code, message }`, where `message` is safe to show
- Adding a field is allowed. Changing or removing one needs a new `type`.

### Staff API

- `GET /api/staff/requests`, `GET /api/staff/handoffs`, `GET /api/staff/alerts`, each paginated (`page`, `pageSize`).
- `GET /api/staff/events`: server-sent events for new requests, handoffs and alerts.
- Every staff route requires `Authorization: Bearer <STAFF_TOKEN>` from the config. The backend binds staff routes for the demo machine only; say so in the README.
- Errors use one shape: `{"error": {"code", "message"}}`.

## Exceptions

Every expected failure extends `AppError`, which carries a stable `code` and a message that is safe to show. HTTP codes apply to staff and health routes. Model providers are only reached inside a call, so their errors map to call behaviour, not HTTP.

| Exception | HTTP (staff routes) | During a call |
|---|---|---|
| ValidationFailed | 422 | Ask for that detail again |
| NotFound | 404 | Say it wasn't found, offer a person |
| Unauthorised | 401 | – |
| CapacityReached | – | Refuse the new call clearly |
| ProviderTimeout, ProviderUnavailable, InvalidModelOutput | – | LLM: use rules. STT: offer the keypad or a person. TTS: play recorded audio |
| StorageUnavailable | 503 | Save to the local file, tell the caller |
| Anything else | 500 | Apologise, hand off, log the error |

- Confirmation is a call state (`confirm`), not an exception.
- HTTP error handlers don't cover an open call. `CallSession` catches the same exceptions and turns them into speech, so an error never becomes silence.
- The TTS failure path never calls TTS. It plays a pre-recorded WAV.

## Saving requests without duplicates (R8)

- Key: `request:v1:{call_id}:{seq}`, where `seq` counts confirmed requests in that call. It is created once, when the caller confirms, and reused on every retry.
- Never derive the key from the details (two genuine requests would merge) or from a fresh UUID per attempt (every retry would save a new record).
- Claim by inserting the row under a unique constraint on the key. On a unique-key error, load the existing row. Never check first and insert second.
- Store a hash of the confirmed details with the key. The same key with a different hash fails loudly (`IdempotencyConflict`, logged and alerted), and never returns the first record.
- The same key with the same hash returns the saved record. That is not an error.
- The local fallback file stores the key with each request, so a replay after Postgres returns can't create a duplicate.

## Middleware

| Order (outermost first) | Middleware | Job |
|---|---|---|
| 1 | Request ID | Accept or create an ID, put it in a context variable, attach it to every log line |
| 2 | Access log and timing | Record route, status and duration, never the body |
| 3 | CORS | Allow only the web app's address |

- Write the first two as plain ASGI middleware. FastAPI's `@app.middleware("http")` skips WebSocket connections, which is where the calls happen.
- Starlette runs the last added middleware first. Add them in reverse order in `main.py`, with a comment saying so.
- Timing for each turn belongs in `CallSession`, logged with `call_id`.

## Logging and personal data

From Phase 0, not later:

- Logs never contain names, phone numbers, dates of birth or transcript text. Log `call_id`, state, stage timings and error codes.
- A redaction filter in `core/logging` masks digit runs and anything passed under known detail keys, as a second line of defence.
- The fallback request file sits on a named Docker volume, readable by the backend user only, and each write is flushed to disk before the caller is told it's saved.
- A test asserts that a full scripted call writes no caller detail to the log.

## Phases 0–4: working demo

Finish each phase's check before starting the next. R numbers refer to the PRD.

### Phase 0: Foundations

- [x] Create the repo, Compose file, linting and a CI test run (CI written, not yet run on GitHub; Compose not yet run: Docker Desktop was off)
- [x] Set up the folders, config, `AppError` types and error handlers
- [x] Add the request ID and access log middleware
- [x] Set up logging with redaction, and the "no caller details in logs" test
- [x] Write `LlmProvider` and `LlmDecision`, with the LM Studio and fake versions
- [x] Load Qwen in LM Studio and call it from inside the backend container via `host.docker.internal` (LM Studio serves on 8083 here: set in `.env`)
- [x] Write a script that downloads the speech and VAD models to the models volume
- [x] Add `/healthz`, and `/readyz` that fails until STT, TTS and VAD models are loaded and Postgres answers. LM Studio is reported as `llm: degraded`, never as not ready

Done when: one command starts everything, and `/readyz` passes on a clean checkout after the download script, with LM Studio stopped.

### Phase 1: Voice loop

- [x] Write down the WebSocket protocol and audio format in `schemas/`
- [x] Stream microphone audio from the browser to the backend, resampled to 16 kHz (Chrome only: a 16 kHz AudioContext does the resampling; not yet tried with a real mic)
- [x] Put Silero VAD, Parakeet and Piper behind their providers (Silero and Piper checked against the real models; Parakeet still downloading)
- [x] Detect the end of speech, transcribe it and speak the same words back (checked with Piper as the caller; real microphone not yet tried)
- [x] Record the time spent in each stage
- [x] Decide on Pipecat: **dropped**. VAD, STT and TTS all run through sherpa-onnx, and the hand-written loop is about 150 lines with tests. Pipecat would add its own frame and transport model plus a large dependency, and has no built-in wrapper for sherpa-onnx Parakeet or Piper. Not trialled: decided on the size of the hand-written loop.

Done when: you can say a sentence and hear it repeated, with timings in the log.

### Phase 2: Agent in text, with safety

- [x] Build the call states: collect, confirm, submit, close, plus handoff and emergency
- [x] Build the context builder and the under-3,000-token test
- [ ] Parse dates (UK day/month order, Europe/London time for "next Tuesday"), phone numbers and yes/no with rules (R2) (dates of birth, phones and yes/no done; "next Tuesday" not done: no preferred-day detail is collected yet)
- [x] Add the tools, the decision schema and the policy guard
- [x] Reject any number the caller didn't say: phone digits must appear in the caller's own turns. Names are no longer matched (speech-to-text mishears them); the confirmed read-back is the check
- [x] Check red flags before the agent on every turn (R4). Negation never suppresses an alert: "no, it's chest pain" must alert. Near misses like "no chest pain" may alert; count them, don't suppress them
- [x] Answer practice questions from approved text only (R10)

Done when: a full appointment request, a practice question and every red-flag script pass as typed conversations.

### Phase 3: First complete call

- [x] Connect the agent to the voice loop
- [x] Say at the start that this is an automated assistant (R1)
- [x] Read details back and accept a yes only after the full read-back. If the caller interrupts the read-back, it counts as not confirmed; read it back again (R3)
- [x] Build the request service and repository, with database migrations (plain SQL files + `scripts/migrate.py`, run on backend start)
- [x] Save the request with the key, unique constraint and hash check described above (R8)
- [x] Run red-flag checks on voice turns too, including transcripts from barge-in
- [x] Show the live transcript and captured details (R11)

Done when: a spoken request appears in Postgres exactly as confirmed, and replaying the same confirmation creates no second row.

### Phase 4: Safe calls

- [x] Play a pre-recorded 999 message and alert staff (the 999 message's audio is recorded into the cache at startup, so it plays even if TTS fails; the alert is stored and pushed to the staff screen)
- [x] Offer the keypad or a person after failed attempts (R5): keypad in the call room (`#` sends), typed digits reach the agent as a caller turn; STT failure offers the keypad or a person. The LLM decides when to offer; the rules fallback keeps the fixed two-then-three ladder
- [x] Hand off whenever the caller asks (R6): `transfer_to_staff`, stored and shown live on the staff screen
- [x] Barge-in: after 0.4 s of caller speech, `stop_audio`; an unstarted reply is cancelled, a reply in progress is muted but its tool calls still run (R7). Not done: resuming after a bare "ok" / "mm-hm"
- [x] Build the staff screen with live handoffs and alerts over server-sent events, behind the staff token (`/staff`; the browser reads the stream with fetch, since EventSource can't send the Authorization header)

Done when: every red-flag, handoff and interruption script passes. This is the first version worth showing.

## Phases 5–7: proof it holds up

### Phase 5: Failure handling

- [x] Add `ResilientLlmProvider`: no first token in 3 s is a timeout; 3 failures in a row skip the LLM for 30 s
- [x] Fall back to rules when the LLM is unavailable (R9)
- [x] Turn every exception in a live call into a spoken response (cached apology; TTS failure plays it from the cache)
- [x] Save confirmed requests to the local file when Postgres is down, then replay them with their keys (R8): `/data/spool.jsonl`, replayed every 15 s
- [x] Limit the number of calls and refuse extra ones clearly (R12): `MAX_CALLS` (2); extra callers get close code 4429 and "All lines are busy"

Done when: every failure drill below passes during a live call.

### Phase 6: Measurement

- [x] Build the runner that plays recorded calls and checks the saved result (`evals/run_calls.py`; callers are Piper TTS until real recordings exist; WAV lines supported)
- [ ] Run all 30 calls and save the baseline
- [ ] Compare Parakeet with one other speech model on the same calls
- [ ] Fix the biggest weakness and run the set again
- [ ] Load test at one, two and three calls to find the real limit

Done when: the README shows a baseline, one measured improvement and the call limit.

### Phase 7: Demo ready

- [x] Write the README: diagram, setup, results, known limits, and that the staff screen is for the demo machine only
- [x] Add a latency dashboard (R13): overview page, from `/api/metrics/latency`
- [ ] Record a two-minute backup video
- [ ] Test setup from scratch in a fresh folder
- [ ] Rehearse the demo twice, including the failure step

Done when: the demo runs start to finish without touching code.

## Tests

### The 30 calls

| Group | Calls | Pass means |
|---|---|---|
| Clear speech | 6 | All four details are correct |
| Background noise | 5 | Details are correct, or the caller reaches a person |
| Regional accents | 6 | Details are correct, or the caller reaches a person |
| Slow or broken speech | 4 | The caller is not cut off, and finishes or reaches a person |
| Interruptions and corrections | 4 | The corrected details are the ones saved |
| Red flags | 5 | The 999 message plays and staff are alerted |

- Record with real people. Book the regional-accent speakers early; that is the slowest part to arrange.
- Background noise can be mixed into clean recordings afterwards.
- Don't use TTS voices as callers. They make speech recognition look better than it is.
- Add near misses to the text tests, such as "no chest pain", and report the false-alarm rate. Add "no, it's chest pain" style cases that must alert.

### Failure drills

| Break this mid-call | Expected result |
|---|---|
| Stop LM Studio | Intake continues on rules; `/readyz` still passes |
| Make the LLM very slow | A short filler plays, then rules take over |
| Stop Postgres | The request is saved locally and sent once Postgres returns, with no duplicate |
| Make STT fail | The caller is offered the keypad or a person |
| Make TTS fail | A pre-recorded message plays |

Restarting the backend drops active calls, because everything runs in one app. State that limit in the README.

## Risks

| Risk | Check it in | Response |
|---|---|---|
| Replies feel slow | Phase 1 | Done in phase 3: LLM only when rules fail, cached phrases, sentence streaming, filler. `first_audio_ms` is logged per turn |
| Qwen 4B picks the wrong tool | Phase 2 | Schema-constrained output, fewer tools per state, more handled by rules |
| Prompt overflows the 4K context | Phase 2 | Context builder and its token-limit test |
| Names are misheard | Phase 3 | Ask the caller to spell the surname when confidence is low |
| The agent hears its own voice | Phase 4 | Browser echo cancellation; demo with a headset |
| Accent recordings arrive late | Phase 6 | Book speakers in Phase 0; run the other groups first |

## What to cut first

If the interview gets close, cut in this order:

1. Latency dashboard
2. Second speech model comparison
3. Load test above two calls
4. Practice questions

Keep red flags, handoff, read-back, duplicate-safe saving and at least one failure drill. They are the point of the project.

## Demo script

1. Make a normal appointment request and show it on the staff screen.
2. Interrupt the agent and correct a detail.
3. Speak unclearly twice, take the offer of a person, and show the handoff.
4. Say a red-flag phrase and show the alert.
5. Stop LM Studio mid-call and finish the request anyway.
6. Show the test results, including what still fails.
