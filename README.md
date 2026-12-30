<div align="center">

# Sam

**A voice receptionist for GP surgeries that can run entirely on one laptop.**

Sam answers the call, takes an appointment request, reads it back and saves it once.<br/>
If a caller describes an emergency, Sam tells them to ring 999 and alerts staff.

[![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](https://docs.docker.com/compose/)
[![CI](https://github.com/inglevivek/sam-voice-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/inglevivek/sam-voice-agent/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/Licence-MIT-1F5C4D)](LICENSE)

[Quick start](#quick-start) · [How it works](#how-it-works) · [Test results](#test-results) · [Project guide](docs/PROJECT_GUIDE.md) · [Production design](docs/PROJECT_GUIDE.md#14-taking-it-to-production)

<img src="docs/images/call.png" alt="The call room: Sam in the centre, with the live conversation on the right" width="880">

</div>

> [!WARNING]
> Sam is a demonstration, not a medical device. It has not been tested with real patients or assessed for clinical safety. Use made-up details only.

## Features

- **Natural conversation.** The language model runs the whole call in its own words, from greeting to goodbye. There is no fixed script.
- **Local by default.** Speech recognition, the language model and the voice all run on your machine. A cloud model is optional.
- **Emergency handling.** The model listens for emergencies on every turn. A separate keyword check also alerts staff, even if the model misses one.
- **Checked details.** Code rejects impossible dates, a birth day the caller didn't say, and phone numbers the model made up.
- **Saved exactly once.** A unique key stops duplicate requests. If the database is down, requests wait in a file on disk.
- **Interruptions.** Callers can talk over Sam, who stops and listens.
- **Live staff screen.** Requests, alerts and handoffs appear as they happen.
- **Developer view.** Every transcript, model reply, action and timing can be watched during a call.

## How it works

```mermaid
flowchart LR
    C(["Caller"]) <-->|WebSocket audio| V["Silero VAD<br/>detects end of speech"]
    V --> S["Parakeet<br/>speech to text"]
    S --> L["Listen<br/>emergency? details?"]
    L --> K["Check and<br/>record details"]
    K --> R["Speak<br/>reply and one action"]
    R --> P["Piper<br/>text to speech"]
    P --> C
    R --> D[("Postgres")]
    S -.->|keyword check| A["Staff screen"]
    L -.->|alert| A
    R -.->|handoff| A

    classDef speech fill:#d0bfff,stroke:#7048e8,color:#1e1e1e
    classDef llm fill:#a5d8ff,stroke:#1971c2,color:#1e1e1e
    classDef code fill:#b2f2bb,stroke:#2f9e44,color:#1e1e1e
    classDef store fill:#ffd8a8,stroke:#e8590c,color:#1e1e1e
    class V,S,P speech
    class L,R llm
    class K,A code
    class D store
```

Each turn uses two language model steps:

1. **Listen:** is this an emergency, and which details did the caller give? Code checks those details before recording them.
2. **Speak:** what should Sam say, and is there an action to take? Speech starts while the rest of the reply is still being written, if the model streams.

The model decides what to say. Code decides whether an action is allowed: a request can't be sent until all four details are recorded. The read-back before sending is an instruction to the model, so it isn't guaranteed.

<details>
<summary><b>What happens when something fails</b></summary>

| Failure | Result |
|---|---|
| The language model fails or stalls | The step is retried, then a recorded apology plays. After two failed turns in a row, the call goes to staff |
| The model fails after an emergency keyword | A recorded message tells the caller to ring 999 |
| Groq is down or over its limit | The local model answers that step |
| Postgres is down | The request is written to disk and sent when Postgres returns |
| All lines are in use | The caller is told that all lines are busy |

</details>

More diagrams are in the [project guide](docs/PROJECT_GUIDE.md), including the full [system architecture](docs/diagrams/01-system-architecture.png).

## Tech stack

| Part | Technology |
|---|---|
| Web app | Next.js 16, React 19, TypeScript |
| Backend | Python 3.13, FastAPI, SQLAlchemy |
| End-of-speech detection | Silero VAD, on CPU |
| Speech to text | NVIDIA Parakeet TDT 0.6B v2 (int8), on CPU |
| Language model | Qwen3-4B in LM Studio, or GPT-OSS 20B or 120B on Groq |
| Text to speech | Piper, a British English voice, on CPU |
| Database | PostgreSQL 16 |

## Quick start

### You need

- [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- [LM Studio](https://lmstudio.ai/) with `qwen/qwen3-4b-2507` downloaded. Sam was built and tested on a laptop with a 6 GB GPU
- Chrome, and ideally headphones

### 1. Get the code

```powershell
git clone https://github.com/inglevivek/sam-voice-agent.git
cd sam-voice-agent
cp .env.example .env
```

In `.env`, set `STAFF_TOKEN` to a long random value. If LM Studio doesn't use port 1234, change `LLM_BASE_URL` too.

### 2. Start LM Studio's server

```powershell
lms server start
```

The backend loads the model for you, with 8,192 tokens of context.

### 3. Download the speech models

This is needed once, and is about 550 MB. It resumes if interrupted.

```powershell
docker compose run --rm backend python -m scripts.download_models
```

### 4. Start Sam

```powershell
docker compose up --build -d
```

Open [localhost:3000](http://localhost:3000). When every check says `ok`, press **Start a call**. The first call after a start can be slow while the models warm up.

<img src="docs/images/home.png" alt="The overview page, showing that every part of the system is ready" width="880">

| Page | What it's for |
|---|---|
| [`/`](http://localhost:3000) | System status and response times |
| [`/call`](http://localhost:3000/call) | Talk to Sam. Press **Dev** to watch each step |
| [`/staff`](http://localhost:3000/staff) | Live requests, alerts and handoffs. Needs `STAFF_TOKEN` |
| [`/settings`](http://localhost:3000/settings) | Choose and test the language model. Needs `STAFF_TOKEN` |

To stop, run `docker compose down`. Adding `-v` also deletes the saved requests.

<details>
<summary><b>Choosing the context size yourself</b></summary>

A model that is already loaded in LM Studio keeps its size:

```powershell
lms load qwen/qwen3-4b-2507 --context-length 4096 -y
```

The whole window is reserved in GPU memory. If it is too large, part of the model moves off the GPU and replies become very slow. A few thousand tokens is enough for a call.

</details>

## Configuration

Set these in `.env`, then run `docker compose up -d` again.

| Variable | Default | Purpose |
|---|---|---|
| `STAFF_TOKEN` | empty | Opens the staff and settings pages. They stay locked while it is empty |
| `LLM_BASE_URL` | `http://host.docker.internal:1234/v1` | LM Studio's address |
| `LLM_MODEL` | `qwen/qwen3-4b-2507` | Local model, until one is chosen on the settings page |
| `GROQ_API_KEY` | empty | Allows Groq to be chosen on the settings page |
| `MAX_CALLS` | `2` | Calls at once |
| `TTS_VOICE` | `en_GB-jenny_dioco-medium` | Sam's voice, from `./models` |
| `POSTGRES_PASSWORD` | `gp` | Database password |

> [!IMPORTANT]
> With Groq selected, the text of each call is sent to Groq, including names, dates of birth, phone numbers and symptoms. Audio stays on your machine.

## Test results

<!-- results:start -->
Thirty scripted calls are spoken into the running app, covering clear speech, noise, different speeds, broken-up answers, corrections and emergencies. A call passes only if every saved detail is right.

| Last full run | Result |
|---|---|
| Calls passed | 19 of 30 |
| Emergencies handled | 5 of 5 |
| Bookings saved | 25 of 25, of which 11 had a wrong detail |
| Wait before Sam replies | 5.7 s median, with two calls at once |

This was on the local model on 30 December 2026, before the latest fixes. The test callers are computer voices, so real callers will differ. The [project guide](docs/PROJECT_GUIDE.md#12-test-results) has the full breakdown.
<!-- results:end -->

## Development

These commands are for PowerShell, and need [uv](https://docs.astral.sh/uv/) and Node.js 24.

```powershell
cd backend
uv run ruff check .
uv run pytest
```

The database tests are skipped unless Postgres is running.

```powershell
cd web
npm ci
npm run typecheck
```

<details>
<summary><b>Spoken, typed and stress tests</b></summary>

Run these from `backend`, with the app and LM Studio running. Set the path first:

```powershell
$env:PYTHONPATH = "."
```

| Test | Command | Time |
|---|---|---|
| 30 spoken calls | `uv run python ../evals/run_calls.py --concurrency 2` | About 30 minutes |
| Typed calls | `uv run python ../evals/text_calls.py http://127.0.0.1:1234/v1` | A few minutes |
| Stress test | `uv run python ../evals/run_stress.py` | About 25 minutes |

The stress test uses its own containers, so your saved requests are safe. It breaks each part of the system during a call and checks that Sam recovers. Results go to `evals/results/`.

</details>

### Project structure

```text
backend/
  app/agent/         Conversation, prompt and detail checks
  app/voice/         Audio, turns and interruptions
  app/providers/     Speech and language models
  app/safety/        Emergency keywords and recorded messages
  app/services/      Saving requests and notifying staff
  app/repositories/  Database queries
  migrations/        Database schema
web/app/             Overview, call, staff and settings pages
evals/               Spoken, typed and stress tests
docs/                Project guide and diagrams
```

## Known limits

- **Accuracy:** names are often misheard, and the caller's "yes" to the read-back is the main safeguard.
- **Speed:** replies take several seconds on a laptop GPU.
- **Scale:** the app is one process with two calls at once. Restarting it drops active calls.
- **Security:** the staff pages share one token, and nothing is hardened for a public network. Keep it on your own machine.
- **Calls come from a browser,** not a phone line, and only Chrome is supported.

The guide describes [how this would be taken to production](docs/PROJECT_GUIDE.md#14-taking-it-to-production).

## Documentation

- [Project guide](docs/PROJECT_GUIDE.md): architecture, design decisions, test results and production design
- [Diagrams](docs/diagrams): images, plus files you can edit in Excalidraw
- [Development plan](DEV_PLAN.md): the original plan and how decisions changed

## Licence

Released under the [MIT Licence](LICENSE). The speech and language models have their own licences.
