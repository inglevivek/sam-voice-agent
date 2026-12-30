# qloop: project guide

A voice receptionist for a UK GP surgery, made by Quantum Loops AI. By default it runs entirely on one laptop. A cloud language model (Groq) can be switched on from the settings page. This guide describes the code as it stands on 30 December 2026. `DEV_PLAN.md` records the earlier designs, so where the two differ, this guide is the current one.

Each diagram is an editable file in `docs/diagrams/`. Open the `.excalidraw` files at excalidraw.com or in the VS Code Excalidraw extension.

## 1. What it does

"Sam" answers the surgery's phone line, played by a browser call room. On a call, Sam:

- takes an appointment request: full name, date of birth, callback number and reason;
- reads the four details back, and sends the request once the caller agrees;
- spots possible emergencies, tells the caller to ring 999 and alerts staff at once;
- answers a few approved questions, such as opening hours;
- puts the caller through to a person when they ask.

Staff watch a live screen of requests, handoffs and alerts. Sam never books a time or gives medical advice: the team rings the patient back.

"Putting through" is simulated. The handoff appears on the staff screen and Sam ends the call; there is no phone line to transfer.

## 2. System architecture

![System architecture](diagrams/01-system-architecture.png)

| Part | Choice | Why |
|---|---|---|
| Web | Next.js: `/`, `/call`, `/staff`, `/settings` | Call room, staff screen, latency dashboard and choice of LLM |
| Backend | One FastAPI app, Python 3.13 | One process is simple to run and reason about |
| Browser audio | WebSocket, raw PCM16 | Works with plain browser APIs; no media server needed |
| End of speech | Silero VAD | Small and quick on CPU |
| Speech to text | Parakeet TDT 0.6B v2, int8 | Fast on CPU: 128 ms median with 8 threads |
| Text to speech | Piper, `en_GB-jenny_dioco-medium` | British voice, quick on CPU |
| Language model (default) | Qwen3-4B, 4-bit, in LM Studio | Fits a 6 GB GPU and supports JSON-schema output |
| Language model (optional) | GPT-OSS 20B or 120B, on Groq | Faster and larger, but callers' words leave the laptop |
| Database | Postgres 16 | `INSERT ... ON CONFLICT DO NOTHING` makes saving once simple |
| Staff updates | Server-sent events | Data flows one way, so a second WebSocket isn't needed |

Speech runs on the CPU so that the language model has the whole GPU.

This is a **cascaded** design: separate models for hearing, thinking and speaking. A single speech-to-speech model can be faster and sound more natural, but the cascade lets each stage be inspected, tested and swapped, and lets code check details before they are saved.

### Choosing the language model

`LlmSwitch` sends each LLM step to the provider chosen on `/settings`. The choice is saved in `/data/settings.json`, overrides the environment, and applies to every call from its next LLM step.

| | LM Studio | Groq |
|---|---|---|
| Runs on | This laptop's GPU | Groq's cloud |
| Models | Qwen3-4B | GPT-OSS 120B or 20B |
| Reply format | JSON schema, streamed | One forced function call, returned whole |
| Needs | The model loaded | `GROQ_API_KEY` in `.env` |

- **If Groq fails**, LM Studio answers that step. A rejected request (400) is tried once more first. After a rate-limit reply, Groq is skipped for as long as it asks, up to 60 s; after a timeout, for 30 s.
- **Why a function call:** GPT-OSS read the tools described in the prompt as real functions and tried to call them, which Groq rejected. Making the whole reply one real function fixed most of this: 14 of 16 test requests were accepted, before the retry was added.
- **Models left out:** Groq's site lists Llama 3.1, Llama 3.2 and Compound Mini as shut down.
- **Free-tier limits** seen on this account for the 120B model: 8,000 tokens a minute and 100 requests a day. A request is about 3,200 tokens and a booking takes about 15 requests, so expect about six calls a day.

### Several calls at once

Each call has its own WebSocket, call ID, conversation and details, so two browser tabs are two separate calls. Both use one copy of each model. LM Studio is set to run up to four requests side by side. It keeps no conversation: the backend sends the full prompt every time. Two short requests sent together ran at 56 tokens a second each, against 63 for one alone. Whether two long calls fit in the loaded context together has not been tested.

### Deployment

![Deployment](diagrams/08-deployment.png)

Three containers run in Docker Compose. LM Studio runs directly on Windows to use the GPU, and the backend reaches it at `host.docker.internal`. Every published port is bound to `127.0.0.1`, so nothing is reachable from the network.

## 3. Data flow of one turn

![Data flow of one turn](diagrams/02-turn-data-flow.png)

1. The browser sends 16 kHz audio in 20 ms frames.
2. Silero decides the caller has finished after 0.5 s of silence.
3. Parakeet turns that speech segment into text. The segment keeps 0.3 s of audio from before the detected start, because Silero clips the first sound of some words.
4. `parsing.for_llm` turns spoken numbers into digits and joins spelled letters. "Hurst, H U R S T" becomes one exact spelling.
5. **Listen:** the LLM returns `emergency` and any details it heard. Code checks and records them.
6. **Speak:** the LLM returns the request's status, what to say, and one action.
7. `SayReader` pulls sentences out of the JSON while it is still streaming, so Piper can start straight away. Long sentences, such as the read-back, are cut at commas and colons once 25 characters have passed. The words appear on screen with their audio, not before it.
8. The action runs after the words.

Turns run in their own task, so the receive loop keeps reading audio while Sam thinks or talks.

## 4. The agent

![Agent logic](diagrams/03-agent-logic.png)

The LLM writes everything Sam says, from greeting to goodbye. Code gives it accurate facts, runs its tools and reports what happened.

### Two steps per turn

| Step | The LLM returns | Code does |
|---|---|---|
| Listen | `emergency`, `update_details` (four fields) | Checks and records the details, alerts staff |
| Speak | `request`, `say`, `action` | Speaks each sentence, then runs the action |

One combined step was faster, but Qwen3-4B then spoke from out-of-date facts. It asked for details the caller had just given, and said a request was sent when it wasn't.

The `request` field is the key to truthful replies. Code works out which statements about the request are true, such as "cannot be sent yet: ask for their phone number", and offers only those. The model must write one just before its words, so its words tend to match it.

### Tools

| Tool | Purpose | Check in code |
|---|---|---|
| `update_details` | Record or correct a detail | Date of birth is a real past date, at most 120 years ago, and the caller said its day of the month. Phone has 10 to 15 digits, all said by the caller, and an 07 number has all 11. A recorded date of birth or reason changes only on the caller's own new words |
| `submit_request` | Send the request | Offered only when all four details are recorded and none changed this turn |
| `alert_emergency` | Alert staff | One alert per call |
| `transfer_to_staff` | Hand over to a person | None |
| `end_call` | Hang up after the goodbye | Refused once if a request is still unsent |

When a check fails, the reason goes back to the LLM, which gets another try. A turn has at most three speak steps.

### Prompt and context

- The system prompt never changes, so LM Studio and Groq can reuse its cached prefix. The call's current state goes last.
- It covers tone, emergencies, how a call flows, how speech recognition mishears, the tools, the limits and examples.
- The app asks LM Studio for the size of the loaded context window, reserves 400 tokens for the reply, and drops the oldest messages only if the call would not fit.
- The temperature is 0.4: enough to vary the wording, low enough to copy details exactly.

### Call states

![Call states](diagrams/04-call-states.png)

The state is mostly a label for the screen; it does not script the conversation. An emergency or a handoff can also happen after a request has been sent, which the diagram leaves out for clarity.

## 5. Emergencies and handoff

![Emergency and handoff](diagrams/07-emergency-and-handoff.png)

There are two independent checks on every turn:

- **The LLM** judges whether someone may be in danger. It understands phrasing that a word list misses.
- **A keyword check** (`safety/red_flags.py`, nine categories) needs no model or network. It alerts staff at once and warns the LLM.

In the keyword check, "no" never cancels an alert, because "no, it's chest pain" must always alert. The cost is some false alarms.

If the LLM marks an emergency but does not say "999", it is told to say it. If the LLM can't answer after a keyword match, a recorded 999 message plays.

## 6. Barge-in

![Barge-in](diagrams/05-barge-in.png)

After 0.6 s of caller speech, the browser is told to drop its queued audio. An earlier limit of 0.4 s fired on breaths and echo.

A reply that has started is muted rather than cancelled. The LLM writes its action after its words, so cancelling could lose a request that was being sent.

## 7. Saving once

![Saving once](diagrams/06-save-once.png)

- **Key:** `request:v1:{call_id}:{seq}`. It is made once per confirmed request and reused on every retry.
- **Claim:** one `INSERT ... ON CONFLICT DO NOTHING`. The database's unique constraint picks the winner, so there is no gap between checking and inserting.
- **Hash:** the same key with different details raises `IdempotencyConflict` instead of returning the wrong record.
- **Postgres down:** the request is written to a local file and flushed to disk before Sam says it was sent. It is replayed every 15 s with the same key. If the first insert did in fact succeed, the replay changes nothing.

### Database

![Database](diagrams/09-database.png)

`call_events.detail` holds a category such as `chest_pain`, never the caller's words. Plain SQL migrations run when the backend starts.

## 8. When things fail

| Failure | What happens |
|---|---|
| LLM slow or broken | The speak step is retried, up to three tries. Then a recorded apology plays |
| LLM fails two turns in a row | The caller is handed to staff |
| LLM fails three times in a row | The circuit breaker skips it for 30 s |
| Groq slow, down or over its limit | LM Studio answers that step, so the call carries on |
| Nothing heard in a second or more of speech | Sam says so and asks again |
| Speech to text fails | Sam asks the caller to repeat |
| Text to speech fails | An apology recorded at startup plays |
| Postgres down | Requests go to the spool file; alerts still reach open staff screens, but aren't stored |
| All lines busy | The caller sees "All lines are busy" (`MAX_CALLS`, default 2) |
| LM Studio down | `/readyz` still passes and gives the reason, such as `model not loaded` |
| Backend restarts | Live calls drop. This is a known limit |

## 9. Interfaces

### Call WebSocket: `/ws/calls`

| Direction | Messages |
|---|---|
| Browser to backend | Binary audio (640 bytes per 20 ms), `hangup` |
| Backend to browser | Binary audio (22.05 kHz), `call_started`, `transcript`, `state`, `stop_audio`, `error`, `call_ended`, and `dev` in dev mode |

The route checks the `Origin` header itself, because CORS does not protect WebSockets. Close codes: 1008 for a wrong origin, 1013 while models load, 4429 when lines are busy.

### HTTP

| Route | Purpose |
|---|---|
| `GET /healthz`, `GET /readyz` | Alive; ready to take calls |
| `GET /api/metrics/latency` | p50, p95 and maximum per stage |
| `GET /api/staff/requests`, `/handoffs`, `/alerts` | Paginated lists |
| `GET /api/staff/events` | Live server-sent events |
| `GET`, `PUT /api/settings/llm` | Read or change the LLM. The Groq key is never accepted or returned |
| `POST /api/settings/llm/test` | One made-up turn on the LLM in use, with no fallback |

Staff and settings routes need `Authorization: Bearer <STAFF_TOKEN>`, compared in constant time. Errors have one shape: `{"error": {"code", "message"}}`.

## 10. Code layout

![Code layers](diagrams/10-code-layers.png)

| Rule | Reason |
|---|---|
| `agent/` never imports `voice/` | Whole calls can be tested as text |
| `safety/` makes no network or model calls | It works when everything else is down |
| Services own transactions; repositories only run queries | Business rules live in one place |
| Models sit behind small interfaces | Tests use fakes, and a model can be swapped |

Files to know: `agent/agent.py` (the loop), `agent/prompt.py` (prompt and schemas), `voice/call_session.py` (audio, turns, barge-in), `services/requests.py` (saving), `providers/llm/switch.py` (LM Studio or Groq), `safety/red_flags.py`.

## 11. Privacy and security

- With LM Studio, audio and text stay on the laptop.
- With Groq, audio still stays, but the text of the conversation goes to Groq's servers, including names, dates of birth, phone numbers and symptoms. The settings page says so. Use made-up details.
- Logs hold call IDs, states and timings. A redaction filter masks digits and known detail fields as a second defence.
- Dev mode shows transcripts and is available only when `APP_ENV=dev`.
- The staff screen has one shared token and is for the demo machine only.
- Real use would need user accounts, encryption in transit and at rest, retention rules, an audit trail, a data protection impact assessment, and clinical safety work under the NHS standards DCB0129 and DCB0160.

## 12. Test results

Spoken calls are played by a synthetic voice into the running system, and the saved record is compared with what the caller said.

| Run (30 December 2026) | Result | First audio, median | First audio, p95 |
|---|---|---|---|
| Emergencies, 02:09 | 5 of 5 passed | 1.9 s | 2.4 s |
| Clear bookings, 02:12, before the speech fixes | 0 of 3 passed | 2.5 s | 3.3 s |
| Clear bookings, 12:50, after the speech fixes | 3 of 6 passed | 4.7 s | 7.5 s |

In the 12:50 run all six calls saved a request. The three failures were mishearings: two phone numbers lost a digit, and "Brown" was saved as "Bran". The app now refuses an 07 number with a missing digit.

Replies were slower during the day than overnight, with a median of 5.7 s in one later run. Speech to text slowed down as well as the LLM, so the whole laptop was running slower. These calls ran two at a time. One likely cause was found later that day: the driver was holding the GPU at 1005 MHz of a possible 3105, reporting a thermal limit at only 57 °C. A quiet or eco power mode is suspected, but not confirmed.

**Last full 30-call run (30 December, 14:02): 19 of 30 passed.** It ran on LM Studio, before the changes described under "Changes since the full run". The first full run, before four fixes, passed 19 of 29; its test script crashed before the last call.

| Group | First run | Last full run |
|---|---|---|
| Clear speech | 5 of 6 | 4 of 6 |
| Background noise | 3 of 5 | 4 of 5 |
| Slow or fast speech | 4 of 6 | 2 of 6 |
| Broken speech | 2 of 4 | 1 of 4 |
| Corrections | 1 of 4 | 3 of 4 |
| Emergencies | 4 of 4 | 5 of 5 |

In the last full run every booking was saved and every phone number was right. Median first audio was 5.7 s, and 9.8 s at the 95th percentile. The 11 failures each had one wrong detail:

| Wrong detail | Calls | Example |
|---|---|---|
| Name | 5 | "Brown" saved as "Bran" (three calls); "Jayne", spelled out, saved as "Joine" |
| Reason | 3 | The first words were lost: "has been really painful since the weekend" |
| Date of birth | 3 | The wrong day of the month |

The four fixes between the runs were: a corrected phone number was read back properly but the old one was saved; the first half of a number given in two parts was lost; "er" was saved as part of a name; and a name given with its spelling was garbled. The first three held up in the last full run. Spelled names still fail in speech.

Two things stood out in the transcripts:

- **The LLM filled in a day it didn't hear** (since fixed). "Third of June 2001" was heard as "Heard of June 2001". It recorded 1 June, then read back only "June 2001", which hid the guess.
- **The scripted caller says yes to a wrong read-back.** It agreed to "Peter Bran". A real caller might have corrected some of these, so the results don't show how well the read-back works.

**Changes since the full run.** The 30 calls have not been repeated on the current build.

| Change | What was tested |
|---|---|
| A date of birth is recorded only if the caller said its day | Typed calls: Sam asks again, then records the right date. The four spoken calls replayed all passed, but none triggered the check |
| Long sentences are spoken in parts | The same two spoken calls before and after, one at a time: waits before the final read-back fell from 6.7 s and 7.4 s to 5.7 s and 5.1 s. The median stayed at about 4 s |
| Groq | One spoken booking with the 20B model: all details right, median first audio 1.8 s, p95 4.9 s. LM Studio answered three steps after a rate limit. The 120B model has not had a full spoken call on this version |

**Stress run, 24 December, on the previous agent design:** 20 of 26 checks passed. It held one call at a time within its limits, not the default two. Postgres recovery, duplicate prevention and dropped connections passed. Failures included slow replies with a slow LLM, and requests lost when a caller hung up within a second of confirming. It has not been repeated on the current design.

**Unit tests:** these use fake models and cover the agent, the voice session, saving, emergencies and the choice of model. GitHub runs them on every push. The database tests are skipped there, because that run has no Postgres.

## 13. Known limits

- **The read-back is an instruction, not a rule.** Code stops a request being sent in the same turn as a change, but it does not check that all four details were read aloud.
- **Latency is well above the original 500 ms target.** Two LLM steps per turn are part of the cost; section 12 has the figures.
- **A misheard month or year can still be guessed.** Only the day is checked against what the caller said.
- **Groq's free tier is too small for real use.** Once it runs out, calls fall back to the slower local model.
- **Names are often misheard**, even when spelled out. The read-back is the caller's chance to catch it.
- **Test callers are synthetic voices**, which are easier to recognise than people on a phone line.
- **One process, two calls.** Live events and latency figures are kept in memory, and a restart drops calls.
- **Chrome only**, because the page relies on a 16 kHz `AudioContext`.
- **No phone network.** Calls come from a browser.

## 14. Taking it to production

This is a proposal. None of it is built.

![Production design](diagrams/11-production.png)

| Area | Today | Production |
|---|---|---|
| Calls | Browser | Telephony provider or SIP trunk. Phone audio is usually 8 kHz, so speech to text must be tested again |
| Speech models | Inside the backend, on CPU | Separate services, scaled on their own |
| Language model | LM Studio, a desktop tool | vLLM on GPU servers, which batches many callers together, or a managed API under contract |
| Live calls | One process | Several voice servers. A call stays on one server for its lifetime |
| Scaling | Fixed at two calls | On active calls, not CPU. A server finishes its calls before it is shut down |
| Staff events | In memory | Redis, so every server can reach every staff screen |
| Database | One container | Managed Postgres with a replica, backups and tested restores |
| Access | One shared token | Staff logins with roles, and an audit log |
| Secrets | `.env` | A secrets manager |
| Releases | By hand | The spoken calls run on every change, then a small share of calls goes first |

**Compliance in the UK:** UK GDPR and a data protection impact assessment, the NHS Data Security and Protection Toolkit, and clinical safety cases under DCB0129 and DCB0160. A cloud LLM also needs a data processing agreement and an approved hosting region.

**Capacity example.** 1,000 calls a day at 3 minutes each is 3,000 call-minutes. If 20% arrive in the busiest hour, that is 600 ÷ 60 = 10 calls at once on average. Plan for 20 to 30 to cover peaks. These are example figures, not measurements.

**Order of work:** accuracy with real callers first, then security and clinical safety, then telephony, then scale.

## 15. Run it

See `README.md` for first-time setup. Day to day, with Docker Desktop running and the model loaded in LM Studio:

```powershell
docker compose up -d
```

```powershell
curl.exe http://localhost:8000/readyz
```

Then open `http://localhost:3000/call`, `/staff` or `/settings`. To use Groq, add `GROQ_API_KEY` to `.env`, run `docker compose up -d` again so the backend reads it, and choose Groq on the settings page.
