"""Draws every diagram as an editable .excalidraw file. Run: python build.py

Node: "id | col,row | colour | label"      Group: "label | node ids"
Edge: "a > b | label | sides [shift]"      sides: exit and entry side (T B L R), each with an optional offset in px,
                                           e.g. "R-20 T"; shift moves the middle segment, or sets a lane's distance.
Prints a warning when an arrow crosses a box or two labels collide.
"""

import json
import re

COLOURS = {
    "blue": ("#a5d8ff", "#1971c2"), "green": ("#b2f2bb", "#2f9e44"), "orange": ("#ffd8a8", "#e8590c"),
    "red": ("#ffc9c9", "#e03131"), "purple": ("#d0bfff", "#7048e8"), "yellow": ("#ffec99", "#f08c00"),
    "gray": ("#dee2e6", "#495057"),
}  # fmt: skip
W, FS, LFS, LH = 240, 16, 14, 1.25


def draw(name, title, nodes, edges, groups="", cw=400, rh=160, w=W):
    els, boxes, segs, labels = [], {}, [], []
    n = 0

    def base(kind, x, y, w_, h, **kw):
        nonlocal n
        n += 1
        return {
            "id": f"{name}-{n}", "type": kind, "x": x, "y": y, "width": w_, "height": h, "angle": 0,
            "strokeColor": "#1e1e1e", "backgroundColor": "transparent", "fillStyle": "solid", "strokeWidth": 2,
            "strokeStyle": "solid", "roughness": 1, "opacity": 100, "groupIds": [], "frameId": None, "index": None,
            "roundness": None, "seed": n * 7919, "version": 1, "versionNonce": n * 104729, "isDeleted": False,
            "boundElements": [], "updated": 1, "link": None, "locked": False, **kw,
        }  # fmt: skip

    def text(s, x, y, fs=FS, align="center", container=None, colour="#1e1e1e"):
        lines = s.split("\n")
        tw, th = max(len(ln) for ln in lines) * fs * 0.52, len(lines) * fs * LH
        ax = x - tw / 2 if align == "center" else x
        el = base("text", ax, y - th / 2, tw, th, text=s, originalText=s, fontSize=fs, fontFamily=2, textAlign=align,
                  verticalAlign="middle", containerId=container, autoResize=True, lineHeight=LH, strokeColor=colour)  # fmt: skip
        return el, (ax, y - th / 2, ax + tw, y + th / 2)

    rows = [[c.strip() for c in ln.split("|")] for ln in nodes.strip().splitlines()]
    for nid, pos, colour, label in rows:
        cx, cy = (float(v) for v in pos.split(","))
        label = label.replace("\\n", "\n")
        h = (label.count("\n") + 1) * FS * LH + 32
        x, y = cx * cw - w / 2, cy * rh - h / 2
        bg, stroke = COLOURS[colour]
        r = base("rectangle", x, y, w, h, backgroundColor=bg, strokeColor=stroke, roundness={"type": 3})
        t, _ = text(label, x + w / 2, y + h / 2, container=r["id"])
        if t["width"] > w - 10:
            print(f"{name}: text too wide in {nid}")
        r["boundElements"].append({"type": "text", "id": t["id"]})
        boxes[nid] = (r, t)
        els += [r, t]

    back = []
    for ln in groups.strip().splitlines():
        label, members = (c.strip() for c in ln.split("|"))
        rs = [boxes[m][0] for m in members.split()]
        x0, y0 = min(r["x"] for r in rs) - 28, min(r["y"] for r in rs) - 48
        x1, y1 = max(r["x"] + r["width"] for r in rs) + 28, max(r["y"] + r["height"] for r in rs) + 28
        back.append(base("rectangle", x0, y0, x1 - x0, y1 - y0, strokeStyle="dashed", strokeColor="#868e96",
                         backgroundColor="#f8f9fa"))  # fmt: skip
        back.append(text(label, x0 + 12, y0 + 18, align="left", colour="#495057")[0])

    def port(nid, spec):
        r, side, off = boxes[nid][0], spec[0], float(spec[1:] or 0)
        mx, my = r["x"] + r["width"] / 2, r["y"] + r["height"] / 2
        return {
            "T": (mx + off, r["y"]), "B": (mx + off, r["y"] + r["height"]),
            "L": (r["x"], my + off), "R": (r["x"] + r["width"], my + off),
        }[side]  # fmt: skip

    for ln in edges.strip().splitlines():
        ends, label, route = (c.strip() for c in ln.split("|"))
        a, b = (e.strip() for e in ends.split(">"))
        out, into, *rest = route.split()
        shift = float(rest[0]) if rest else 0
        (x0, y0), (x1, y1) = port(a, out), port(b, into)
        vert_a, vert_b = out[0] in "TB", into[0] in "TB"
        if vert_a != vert_b:
            pts = [(x0, y0), (x0, y1) if vert_a else (x1, y0), (x1, y1)]
        elif out[0] == into[0]:  # same side: a lane around the outside
            d = shift or 40
            if vert_a:
                lane = min(y0, y1) - d if out[0] == "T" else max(y0, y1) + d
                pts = [(x0, y0), (x0, lane), (x1, lane), (x1, y1)]
            else:
                lane = min(x0, x1) - d if out[0] == "L" else max(x0, x1) + d
                pts = [(x0, y0), (lane, y0), (lane, y1), (x1, y1)]
        elif vert_a:
            m = (y0 + y1) / 2 + shift
            pts = [(x0, y0), (x1, y1)] if abs(x0 - x1) < 1 else [(x0, y0), (x0, m), (x1, m), (x1, y1)]
        else:
            m = (x0 + x1) / 2 + shift
            pts = [(x0, y0), (x1, y1)] if abs(y0 - y1) < 1 else [(x0, y0), (m, y0), (m, y1), (x1, y1)]
        ra, rb = boxes[a][0], boxes[b][0]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        arrow = base("arrow", x0, y0, max(xs) - min(xs), max(ys) - min(ys), points=[[x - x0, y - y0] for x, y in pts],
                     lastCommittedPoint=None, startArrowhead=None, endArrowhead="arrow", elbowed=False,
                     startBinding={"elementId": ra["id"], "focus": 0, "gap": 1},
                     endBinding={"elementId": rb["id"], "focus": 0, "gap": 1})  # fmt: skip
        for r in (ra, rb):
            r["boundElements"].append({"type": "arrow", "id": arrow["id"]})
        els.append(arrow)
        segs += [(p, q, a, b) for p, q in zip(pts, pts[1:], strict=False)]
        if label:
            label = label.replace("\\n", "\n")
            p, q = max(zip(pts, pts[1:], strict=False), key=lambda s: abs(s[0][0] - s[1][0]) + abs(s[0][1] - s[1][1]))
            mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
            up = (label.count("\n") + 1) * LFS * LH / 2 + 4
            t, bb = text(label, mx, my - up, LFS) if p[1] == q[1] else text(label, mx + 8, my, LFS, "left")
            els.append(t)
            labels.append((label, bb))

    for p, q, a, b in segs:
        lo = (min(p[0], q[0]), min(p[1], q[1]))
        hi = (max(p[0], q[0]), max(p[1], q[1]))
        for nid, (r, _) in boxes.items():
            if hi[0] > r["x"] + 1 and lo[0] < r["x"] + r["width"] - 1 and hi[1] > r["y"] + 1 and lo[1] < r["y"] + r["height"] - 1:  # fmt: skip
                print(f"{name}: arrow {a}>{b} crosses {nid}")
        for s, bb in labels:
            if hi[0] > bb[0] and lo[0] < bb[2] and hi[1] > bb[1] and lo[1] < bb[3]:
                print(f"{name}: arrow {a}>{b} crosses label {s!r}")
    rects = [(nid, (r["x"], r["y"], r["x"] + r["width"], r["y"] + r["height"])) for nid, (r, _) in boxes.items()]
    for i, (s, x) in enumerate(labels):
        for s2, z in labels[i + 1 :] + rects:
            if x[2] > z[0] and x[0] < z[2] and x[3] > z[1] and x[1] < z[3]:
                print(f"{name}: label {s!r} overlaps {s2!r}")

    everything = back + els
    top = min(e["y"] for e in everything)
    left = min(e["x"] for e in everything)
    everything.append(text(title, left, top - 45, 26, "left")[0])
    doc = {"type": "excalidraw", "version": 2, "source": "build.py", "elements": everything,
           "appState": {"viewBackgroundColor": "#ffffff", "gridSize": None}, "files": {}}  # fmt: skip
    with open(f"{name}.excalidraw", "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
    assert re.match(r"\d\d-", name)


draw("01-system-architecture", "1. System architecture", r"""
caller | 1,0 | gray | Caller\n(Chrome, headset)
team | 4,0 | gray | Surgery staff
callpage | 1,1 | blue | Call room: /call\n(Next.js)
setpage | 2.5,1 | blue | Settings: /settings\n(chooses the LLM)
staffpage | 4,1 | blue | Staff screen: /staff\n(Next.js)
session | 1,2.2 | green | CallSession\n(one per call)
speech | 0,3.2 | purple | Speech models, on CPU\nSilero VAD, Parakeet STT,\nPiper TTS (sherpa-onnx)
agent | 1,3.2 | green | Agent\n(listen, then speak)
reqsvc | 2,3.2 | green | RequestService\n(saves once)
staffsvc | 3,3.2 | green | StaffService\n+ EventBus
flags | 0,4.2 | red | Red-flag check\n(keywords)
resilient | 1,4.2 | red | LlmSwitch\n(timeouts, breaker, and\nLM Studio if Groq fails)
groq | 0,5.4 | gray | Groq cloud (optional)\nGPT-OSS 20B or 120B
lm | 1,5.4 | gray | LM Studio on Windows\nQwen3-4B, on GPU
spool | 2,5.4 | orange | Spool file\n/data/spool.jsonl
pg | 3,5.4 | orange | Postgres 16
""", r"""
caller > callpage | microphone, speaker | B T
callpage > session | WebSocket:\naudio + JSON | B T
session > speech | audio and text | L T
session > agent | caller's words | B T
session > reqsvc | save request | R15 T
session > staffsvc | alert or handoff | R-15 T
agent > flags | every turn | B-60 T
agent > resilient | prompt + schema | B T
resilient > lm | HTTP, streamed | B T
resilient > groq | HTTPS | B-60 T
setpage > resilient |  | B R-30
reqsvc > spool | if DB\ndown | B-40 T-40
reqsvc > pg | INSERT | B40 T-40
staffsvc > pg | alerts and\nhandoffs | B40 T40
staffsvc > staffpage | server-sent events | R B
staffpage > team |  | T B
""", """
Browser | callpage setpage staffpage
Backend container (FastAPI) | session speech agent reqsvc staffsvc flags resilient
""")

draw("02-turn-data-flow", "2. Data flow of one caller turn", r"""
mic | 0,0 | blue | Microphone\nPCM16, 16 kHz, 20 ms
vad | 1,0 | purple | Silero VAD\n0.5 s of silence\nends the turn
queue | 2,0 | yellow | Segment queue
stt | 3,0 | purple | Parakeet STT
norm | 3,1 | green | Clean-up for the LLM\nspoken numbers to digits,\nspelled letters joined
listen | 2,1 | gray | LLM step 1: listen\nemergency? details?
record | 1,1 | green | Check and record\nthe details
speak | 0,1 | gray | LLM step 2: speak\nrequest, say, action
say | 0,2 | green | SayReader\ncuts sentences and long\nclauses from the JSON
tts | 1,2 | purple | Piper TTS\none piece at a time
play | 2,2 | blue | Browser plays audio\nPCM16, 22.05 kHz
act | 0,3 | green | Run the action\nsubmit, transfer, end call
""", r"""
mic > vad | WebSocket | R L
vad > queue | speech segment | R L
queue > stt | one at a time | R L
stt > norm | text | B T
norm > listen | prompt + history | L R
listen > record | JSON | L R
record > speak | up-to-date facts | L R
speak > say | tokens of "say" | B T
say > tts | text | R L
tts > play | WebSocket | R L
speak > act | "action"\n(last field) | L L 130
""")

draw("03-agent-logic", "3. Agent logic for one caller turn", r"""
in | 1,0 | blue | Caller's words arrive
flag | 1,1 | red | Keyword red-flag check
alert | 2,1 | red | Alert staff,\nwarn the LLM
listen | 1,2 | gray | LLM: listen
tools | 1,3 | green | Record valid details:\nreal date, 10-15 digits,\nday and number said
build | 1,4 | green | Build the speak schema\nfrom the true state
speak | 1,5 | gray | LLM: speak\n(sentences play as\nthey stream)
ok | 1,6 | yellow | Did the reply and\nthe action work?
retry | 2,6 | yellow | Tell the LLM what\nwent wrong (3 steps\nat most)
fallback | 0,6 | red | Recorded line:\napology, or the\n999 message
handoff | 0,5 | red | Hand to staff
done | 1,7 | blue | Wait for the caller
""", r"""
in > flag |  | B T
flag > alert | match | R L
flag > listen | no match | B T
alert > listen |  | B R
listen > tools | emergency, details | B T
tools > build |  | B T
build > speak |  | B T
speak > ok | request, say, action | B T
ok > retry | no | R L
retry > speak |  | T R
ok > fallback | LLM still failing | L R
fallback > handoff | second turn\nin a row | T B
fallback > done | first time | B L
ok > done | yes | B T
""")

draw("04-call-states", "4. Call states", r"""
collect | 1,0 | blue | collect\ngathering four details
confirm | 1,1 | yellow | confirm\nall four recorded,\nreading them back
submit | 1,2 | orange | submit\nsaving
close | 1,3 | green | close\nsaved, anything else?
ended | 1,4 | gray | Call ended
emergency | 0,2 | red | emergency\ntold to call 999,\nstaff alerted
handoff | 2,2 | purple | handoff\ngoing to staff
""", r"""
collect > confirm | fourth detail recorded | B T
confirm > submit | submit_request | B T
submit > close | saved, or spooled | B T
close > ended | end_call | B T
submit > confirm | save\nfailed | R R20 50
collect > emergency | emergency | L T-50
confirm > emergency | emergency | L T50
collect > handoff | asks for a person | R T50
confirm > handoff | asks, or LLM\nfails twice | R-15 T-50
emergency > ended | end_call | B L
handoff > ended | hangs up after\nthe goodbye | B R
""", cw=440)

draw("05-barge-in", "5. Barge-in: the caller talks over Sam", r"""
speech | 1,0 | blue | Caller speaks while Sam\nis talking or thinking
wait | 1,1 | yellow | For 0.6 s or more?
ignore | 2,1 | gray | Ignore\n(breath, echo, click)
stop | 1,2 | red | Send stop_audio:\nbrowser drops its queue
started | 1,3 | yellow | What is Sam doing?
cancel | 0,4 | red | Cancel the turn\n(closes the LLM stream)
mute | 1,4 | green | Mute the rest, let\nthe action finish
save | 2,4 | orange | Let the save finish:\nnever cancelled
note | 1,5 | green | Tell the LLM the caller\ndidn't hear it all
words | 1,6 | yellow | Were there words?
respond | 0,6 | green | Normal turn with\nthe new words
resume | 2,6 | green | LLM carries on from\nwhere it was cut off
""", r"""
speech > wait |  | B T
wait > ignore | no | R L
wait > stop | yes | B T
stop > started |  | B T
started > cancel | reply not started | L T
started > mute | reply under way | B T
started > save | saving a request | R T
cancel > note |  | B L
mute > note |  | B T
save > note |  | B R
note > words |  | B T
words > respond | yes | L R
words > resume | only noise | R L
""")

draw("06-save-once", "6. Saving a request exactly once", r"""
yes | 1,0 | blue | Caller confirms: LLM\nuses submit_request
key | 1,1 | green | Make the key once\nrequest:v1:call_id:seq\nand hash the details
insert | 1,2.3 | orange | INSERT ... ON CONFLICT\nDO NOTHING
new | 1,3.3 | green | New row saved
taken | 0,2.3 | yellow | Load the row that\nhas this key
same | 0,3.3 | green | Return that row\n(not an error)
conflict | -1,2.3 | red | IdempotencyConflict\nlogged, nothing returned
spool | 2,2.3 | orange | Append to spool file,\nfsync to disk
replay | 3,2.3 | purple | Every 15 s: replay\nwith the same key
tell | 1,4.3 | blue | LLM tells the caller\nit has gone through
""", r"""
yes > key |  | B T
key > insert |  | B T
insert > new | row id returned | B T
insert > taken | key already used | L R
taken > same | same hash | B T
taken > conflict | different hash | L R
insert > spool | Postgres down | R L
spool > replay |  | R L
replay > insert | Postgres is back | T T70 40
new > tell |  | B T
same > tell |  | B L
spool > tell |  | B R
""")

draw("07-emergency-and-handoff", "7. Emergency and handoff", r"""
words | 2,0 | blue | Caller's words
rec | 0,1 | red | Recorded 999 message
regex | 1,1 | red | Keyword check\n(9 categories)
llm | 2,1 | gray | LLM: listen, speak
transfer | 3,1 | purple | transfer_to_staff:\nsay so, then hang up
tell | 2,2 | red | Tell the caller to ring\n999 (and Samaritans\nfor self-harm)
check | 3,2 | yellow | Was "999" really said?\nIf not, LLM tries again
event | 1,3.1 | green | StaffService.record
pg | 0,3.1 | orange | call_events table
bus | 1,4.1 | yellow | EventBus
sse | 2,4.1 | green | Server-sent events\n/api/staff/events
screen | 3,4.1 | blue | Staff screen
""", r"""
words > regex | every turn | L T
words > llm |  | B T
regex > rec | if the LLM fails | L R
llm > transfer | wants a person | R L
llm > tell | emergency | B T
llm > event | alert\n(once per call) | B-80 T80 -78
regex > event | alert | B-60 T-60
tell > check |  | R L
transfer > event | handoff | R R 40
event > pg | history | L R
event > bus | live, even if\nPostgres is down | B T
bus > sse |  | R L
sse > screen |  | R L
""")

draw("08-deployment", "8. Deployment on one laptop", r"""
browser | 0,1 | blue | Chrome\n(localhost only)
web | 1,0 | blue | web container\nNext.js, port 3000
backend | 1,1 | green | backend container\nFastAPI, port 8000
pg | 1,2 | orange | postgres container\nhost port 5433
pgdata | 0,2 | orange | postgres-data volume
cpu | 2,0 | purple | CPU: speech models\nSTT 8 threads, TTS 6
lm | 2,1 | gray | LM Studio (Windows)\nQwen3-4B, port 8083
gpu | 3,1 | purple | GPU, 6 GB
models | 2,2 | orange | ./models folder\n(speech model files)
data | 2,3 | orange | backend-data volume\n(spool, LLM choice)
groq | 2,-1 | gray | Groq cloud (optional)\nGPT-OSS 20B or 120B
""", r"""
browser > web | HTTP | T L
browser > backend | WebSocket, REST,\nserver-sent events | R L
backend > pg | asyncpg | B T
pg > pgdata |  | L R
backend > cpu |  | R-20 L -75
backend > groq |  | R-28 L -88
backend > lm | host.docker\n.internal | R L 20
lm > gpu |  | R L
backend > models |  | R15 L 45
backend > data |  | R26 L 20
""", """
Docker Compose | web backend pg
""", cw=440)

draw("09-database", "9. Database", r"""
key | 0,0 | yellow | Unique constraint\non request_key
req | 1,0 | orange | appointment_requests\n\nid: primary key\nrequest_key: unique\ndetails_hash: SHA-256\ncall_id\nfull_name\ndate_of_birth\nphone\nreason\nstatus: 'new'\ncreated_at
ev | 2,0 | orange | call_events\n\nid: primary key\ncall_id\nkind: alert or handoff\ndetail: category only\ncreated_at
idx | 3,0 | yellow | Index on\n(kind, id DESC)
""", r"""
key > req | stops duplicates | R L
req > ev | same call_id\n(no foreign key) | R L
idx > ev | newest first | L R
""")

draw("10-code-layers", "10. Code layers", r"""
core | 0,0 | gray | core/ and middleware/\nconfig, errors, logs\n(used by all layers)
routes | 1,0 | blue | routes/\ncalls, staff, health,\nmetrics, settings
voice | 1,1 | green | voice/\ncall_session, audio
safety | -1,2 | red | safety/\nred_flags, messages
agent | 0,2 | green | agent/\nagent, prompt, state,\nparsing
services | 2,2 | green | services/\nrequests, staff,\nmetrics, health
providers | 1,3 | purple | providers/\nllm, stt, tts, vad
repos | 2,3 | orange | repositories/\nrequests, call_events
models | 1,4 | gray | LM Studio or Groq,\nand speech models
pg | 2,4 | orange | Postgres
""", r"""
routes > voice | WebSocket call | B T
routes > services | staff API | R T40
voice > agent | text in, actions out | L T
voice > services | save, alert | R T-40
voice > providers | speech | B T
agent > safety |  | L R
agent > providers | LLM | B L
services > repos | owns the transaction | B T
repos > pg |  | B T
providers > models |  | B T
""")

draw("11-production", "11. Production design (proposed, not built)", r"""
phone | 0,1 | gray | Patient's phone
tel | 1,1 | blue | Telephony provider\n(SIP trunk, 8 kHz audio)
lb | 2,1 | blue | Load balancer
voice | 3,1 | green | Voice servers\neach call stays on one,\nscaled on active calls
mon | 2,0 | yellow | Monitoring, traces,\naudit logs
pg | 4,0 | orange | Postgres\nprimary and replica
gp | 5,0 | gray | GP booking system
redis | 4,1 | yellow | Redis\nlive staff events
staff | 5,1 | blue | Staff app\nlogins and roles
stt | 2,2.3 | purple | Speech-to-text pool
llm | 3,2.3 | purple | LLM pool\nvLLM on GPUs, or a\nmanaged API
tts | 4,2.3 | purple | Text-to-speech pool
""", r"""
phone > tel | call | R L
tel > lb | audio stream | R L
lb > voice | WebSocket | R L
voice > mon | timings, no\ncaller details | T-40 R
voice > pg | requests | T40 L
pg > gp | after staff check | R L
voice > redis | alerts | R L
redis > staff | live | R L
voice > stt |  | B-60 T
voice > llm |  | B T
voice > tts |  | B60 T
""", """
Private network | mon voice pg redis lb stt llm tts
""")
