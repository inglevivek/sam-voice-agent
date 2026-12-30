"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { DevEntry, DevPanel } from "./dev-panel";

const BACKEND = process.env.NEXT_PUBLIC_BACKEND_URL ?? "http://localhost:8000";
const WS_URL = BACKEND.replace(/^http/, "ws") + "/ws/calls";

const DETAIL_LABELS: [string, string][] = [
  ["full_name", "Name"],
  ["date_of_birth", "Date of birth"],
  ["phone", "Phone"],
  ["reason", "Reason"],
];

const STAGES = ["Details", "Read-back", "Sent"];
const STAGE_INDEX: Record<string, number> = { collect: 0, confirm: 1, submit: 2, close: 3 };
// Talking indicators switch on fast but off slowly, so the gaps between words don't make them flicker.
const TALK_ON = 0.04; // RMS above this: talking
const TALK_OFF = 0.015; // RMS must stay below this ...
const TALK_HOLD_MS = 700; // ... for this long before the indicator turns off
const BARS = 15; // EQ bars for Sam's voice

type Hold = { on: boolean; heard: number };

/** Hysteresis for a talking indicator. Returns true when it changed. */
function hold(h: Hold, level: number, now: number): boolean {
  if (level > TALK_OFF) h.heard = now;
  if (!h.on && level > TALK_ON) return (h.on = true);
  if (h.on && now - h.heard > TALK_HOLD_MS) return !(h.on = false);
  return false;
}

type Line = { role: "caller" | "agent"; text: string; at: number };
type Status = "idle" | "connecting" | "live" | "ended";
type Tab = "conversation" | "request";

// Messages from the backend (see backend/app/schemas/ws.py).
type ServerEvent =
  | { type: "call_started"; call_id: string; sample_rate: number }
  | { type: "transcript"; call_id: string; role: "caller" | "agent"; text: string; final: boolean }
  | { type: "state"; call_id: string; state: string; details: Record<string, string> }
  | { type: "stop_audio"; call_id: string }
  | { type: "call_ended"; call_id: string; reason: "agent_ended" | "transferred" | "server_error" }
  | { type: "error"; call_id: string; code: string; message: string }
  | { type: "dev"; call_id: string; t_ms: number; kind: string; message: string; data: Record<string, unknown> };

function formatDetail(key: string, value: string) {
  if (key !== "date_of_birth") return value;
  const d = new Date(value + "T00:00:00");
  return isNaN(d.getTime()) ? value : d.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}

function formatClock(seconds: number) {
  const m = Math.floor(seconds / 60);
  return `${String(m).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function rms(analyser: AnalyserNode, buf: Float32Array<ArrayBuffer>) {
  analyser.getFloatTimeDomainData(buf);
  let sum = 0;
  for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  return Math.sqrt(sum / buf.length);
}

const Icon = {
  mic: (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <rect x="9" y="3" width="6" height="11" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
    </svg>
  ),
  micOff: (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M15 10V6a3 3 0 0 0-5.7-1.3M9 9v2a3 3 0 0 0 4.5 2.6M5 11a7 7 0 0 0 11.5 5.3M19 11a7 7 0 0 1-.6 2.8M12 18v3M3 3l18 18" />
    </svg>
  ),
  phone: (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5 4h3l2 5-2.5 1.5a11 11 0 0 0 6 6L15 14l5 2v3a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z" />
    </svg>
  ),
  hangup: (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M3 14.5c4.9-4.4 13.1-4.4 18 0l-2.2 2.6-3.6-1.4v-2.6a11 11 0 0 0-6.4 0v2.6l-3.6 1.4z" />
    </svg>
  ),
  code: (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14" />
    </svg>
  ),
  back: (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M15 5l-7 7 7 7" />
    </svg>
  ),
};

export default function CallPage() {
  const [status, setStatus] = useState<Status>("idle");
  const [lines, setLines] = useState<Line[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [endNote, setEndNote] = useState<string | null>(null);
  const [callState, setCallState] = useState("");
  const [details, setDetails] = useState<Record<string, string>>({});
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [now, setNow] = useState(0);
  const [muted, setMuted] = useState(false);
  const [agentTalking, setAgentTalking] = useState(false);
  const [youTalking, setYouTalking] = useState(false);
  const [tab, setTab] = useState<Tab>("conversation");
  const [devMode, setDevMode] = useState(false);
  const [devLog, setDevLog] = useState<DevEntry[]>([]);
  const hangupRef = useRef<() => void>(() => {});
  const micTrackRef = useRef<MediaStreamTrack | null>(null);
  const barsRef = useRef<HTMLDivElement>(null);
  const meterRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLOListElement>(null);

  useEffect(() => {
    if (status !== "live") return;
    const id = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(id);
  }, [status]);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [lines, tab]);

  useEffect(() => () => hangupRef.current(), []); // hang up if the page is left mid-call

  useEffect(() => setDevMode(localStorage.getItem("devMode") === "1"), []);

  // Warn before a call if the LLM can't serve it: the call would run on scripted questions.
  const [llmStatus, setLlmStatus] = useState("ok");
  useEffect(() => {
    fetch(`${BACKEND}/readyz`)
      .then((r) => r.json())
      .then((b) => setLlmStatus(b?.checks?.llm ?? "ok"))
      .catch(() => {});
  }, [status]);

  function toggleDevMode() {
    setDevMode((on) => {
      localStorage.setItem("devMode", on ? "0" : "1");
      return !on;
    });
  }

  function toggleMute() {
    const track = micTrackRef.current;
    if (!track) return;
    track.enabled = !track.enabled; // a disabled track sends silence
    setMuted(!track.enabled);
  }

  async function start() {
    setError(null);
    setEndNote(null);
    setLines([]);
    setDetails({});
    setCallState("");
    setStartedAt(null);
    setMuted(false);
    setStatus("connecting");
    setDevLog([]);
    const t0 = performance.now();
    const note = (message: string, data?: Record<string, unknown>) =>
      setDevLog((prev) => [...prev, { t_ms: Math.round(performance.now() - t0), kind: "browser", message, data }]);
    const dev = devMode;
    let backendZero = 0; // browser time (ms) when the backend's call clock started
    let callStart = 0; // Date.now() when the call went live, for line timestamps
    let endedBy: string | null = null; // the backend said why it is closing
    let hungUp = false; // the caller pressed Hang up
    let connected = false;

    let mic: MediaStream;
    try {
      mic = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch {
      setError("Microphone access is needed for a call. Allow it in the browser and try again.");
      setStatus("idle");
      return;
    }
    micTrackRef.current = mic.getAudioTracks()[0] ?? null;

    let micCtx: AudioContext;
    let worklet: AudioWorkletNode;
    let micAnalyser: AnalyserNode;
    try {
      // shortcut: a 16 kHz context lets the browser resample the mic; Firefox refuses this, so the demo uses Chrome.
      micCtx = new AudioContext({ sampleRate: 16000 });
      await micCtx.audioWorklet.addModule("/mic-worklet.js");
      const source = micCtx.createMediaStreamSource(mic);
      worklet = new AudioWorkletNode(micCtx, "mic-frames");
      micAnalyser = micCtx.createAnalyser();
      micAnalyser.fftSize = 512;
      source.connect(worklet);
      source.connect(micAnalyser);
      worklet.connect(micCtx.destination); // keeps the worklet pulled; it outputs silence
    } catch (e) {
      mic.getTracks().forEach((t) => t.stop());
      setError(`Audio could not start (${e instanceof Error ? e.message : String(e)}). Use Chrome.`);
      setStatus("idle");
      return;
    }

    const playCtx = new AudioContext();
    const out = playCtx.createGain();
    const agentAnalyser = playCtx.createAnalyser();
    agentAnalyser.fftSize = 512;
    out.connect(agentAnalyser);
    agentAnalyser.connect(playCtx.destination);
    let outRate = 22050;
    let playAt = 0;
    const playing = new Set<AudioBufferSourceNode>();

    // Levels drive the EQ bars and the mic meter straight through the DOM: no React render per frame.
    const micBuf = new Float32Array(micAnalyser.fftSize);
    const agentBuf = new Float32Array(agentAnalyser.fftSize);
    agentAnalyser.smoothingTimeConstant = 0.75;
    const freq = new Uint8Array(agentAnalyser.frequencyBinCount);
    // Bars cover ~120 Hz to ~4.5 kHz, where speech is, spaced logarithmically like a real EQ.
    const binHz = playCtx.sampleRate / agentAnalyser.fftSize;
    const edges = Array.from({ length: BARS + 1 }, (_, i) => Math.round((120 * Math.pow(4500 / 120, i / BARS)) / binHz));
    const agentHold: Hold = { on: false, heard: 0 };
    const youHold: Hold = { on: false, heard: 0 };
    let frame = 0;
    const tick = (now: number) => {
      const a = rms(agentAnalyser, agentBuf);
      const y = micTrackRef.current?.enabled ? rms(micAnalyser, micBuf) : 0;
      agentAnalyser.getByteFrequencyData(freq);
      const bars = barsRef.current?.children;
      if (bars) {
        for (let i = 0; i < BARS; i++) {
          let peak = 0;
          for (let b = edges[i]; b <= Math.max(edges[i], edges[i + 1] - 1); b++) peak = Math.max(peak, freq[b] ?? 0);
          (bars[i] as HTMLElement).style.setProperty("--h", Math.min(1, Math.max(0, (peak - 90) / 140)).toFixed(3));
        }
      }
      meterRef.current?.style.setProperty("--level", Math.min(1, y * 8).toFixed(3));
      if (hold(agentHold, a, now)) setAgentTalking(agentHold.on);
      // Sam's own voice leaks into the mic: while Sam talks, only a clearly louder mic counts as the caller.
      if (hold(youHold, agentHold.on ? Math.max(0, y - a) : y, now)) setYouTalking(youHold.on);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);

    if (dev) note("microphone on, 16 kHz audio worklet running");
    const url = WS_URL + (dev ? "?dev=1" : "");
    if (dev) note(`WebSocket connect ${url}`);
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";

    worklet.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(e.data);
    };

    function play(data: ArrayBuffer) {
      const pcm = new Int16Array(data);
      const buf = playCtx.createBuffer(1, pcm.length, outRate);
      const ch = buf.getChannelData(0);
      for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
      const node = playCtx.createBufferSource();
      node.buffer = buf;
      node.connect(out);
      playAt = Math.max(playAt, playCtx.currentTime);
      node.start(playAt);
      playAt += buf.duration;
      playing.add(node);
      node.onended = () => playing.delete(node);
    }

    function stopAudio() {
      playing.forEach((n) => n.stop());
      playing.clear();
      playAt = 0;
    }

    ws.onmessage = (e) => {
      if (e.data instanceof ArrayBuffer) {
        play(e.data);
        return;
      }
      const ev = JSON.parse(e.data) as ServerEvent;
      if (ev.type === "dev") {
        const entry = { t_ms: ev.t_ms + backendZero, kind: ev.kind, message: ev.message, data: ev.data };
        setDevLog((prev) => [...prev, entry].sort((a, b) => a.t_ms - b.t_ms));
        return;
      }
      if (dev && ev.type !== "transcript") note(`received ${ev.type}`, ev.type === "state" ? { state: ev.state } : undefined);
      if (ev.type === "call_started") {
        backendZero = Math.round(performance.now() - t0);
        connected = true;
        outRate = ev.sample_rate;
        callStart = Date.now();
        setStartedAt(callStart);
        setNow(callStart);
        setStatus("live");
      } else if (ev.type === "transcript") {
        const at = Math.floor((Date.now() - callStart) / 1000);
        setLines((prev) => {
          const last = prev[prev.length - 1];
          // Long sentences arrive clause by clause: keep them on one line.
          if (ev.role === "agent" && last?.role === "agent" && !/[.?!]$/.test(last.text))
            return [...prev.slice(0, -1), { ...last, text: `${last.text} ${ev.text}` }];
          return [...prev, { role: ev.role, text: ev.text, at }];
        });
      } else if (ev.type === "state") {
        setCallState(ev.state);
        setDetails(ev.details);
      } else if (ev.type === "call_ended") {
        endedBy = ev.reason;
      } else if (ev.type === "stop_audio") {
        stopAudio();
      } else if (ev.type === "error") {
        setError(ev.message);
      }
    };

    function cleanup() {
      cancelAnimationFrame(frame);
      stopAudio();
      mic.getTracks().forEach((t) => t.stop());
      micTrackRef.current = null;
      void micCtx.close();
      void playCtx.close();
      for (const bar of Array.from(barsRef.current?.children ?? [])) (bar as HTMLElement).style.setProperty("--h", "0");
      meterRef.current?.style.setProperty("--level", "0");
      setAgentTalking(false);
      setYouTalking(false);
      setStatus("ended");
      hangupRef.current = () => {};
    }

    ws.onclose = (e) => {
      if (dev) note(`WebSocket closed (code ${e.code})`);
      if (e.code === 4429) setError("All lines are busy. Please try again in a moment.");
      else if (e.code === 1012) setError("The backend restarted (usually a new version being deployed). Call again.");
      else if (e.code === 1013) setError("The service is starting up. Try again in a moment.");
      else if (endedBy === "server_error") setError("The call failed on the server. Check the backend logs.");
      else if (endedBy === "agent_ended") setEndNote("Sam ended the call.");
      else if (!endedBy && !hungUp)
        setError(
          !connected
            ? "Could not reach the backend."
            : `Lost the connection to the backend (code ${e.code}). It may have restarted.`,
        );
      cleanup();
    };

    hangupRef.current = () => {
      hungUp = true;
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "hangup" }));
      ws.close();
    };
  }

  const active = status === "live" || status === "connecting";
  const stage = STAGE_INDEX[callState] ?? -1;
  const elapsed = startedAt ? Math.max(0, Math.floor((now - startedAt) / 1000)) : 0;
  const lastAgent = [...lines].reverse().find((l) => l.role === "agent");
  const lastCaller = [...lines].reverse().find((l) => l.role === "caller");
  const filled = DETAIL_LABELS.filter(([k]) => details[k]).length;

  let caption = "Press the call button to ring the surgery.";
  if (status === "connecting") caption = "Connecting…";
  else if (status === "live") caption = lastAgent?.text ?? "…";
  else if (status === "ended") caption = endNote ?? "Call ended.";

  const statusText = { idle: "Ready", connecting: "Connecting", live: "Live", ended: "Call ended" }[status];
  const agentState =
    status !== "live" ? "" : agentTalking ? "Speaking" : youTalking ? "Listening" : "Waiting for you";

  return (
    <main className={`room ${devMode ? "with-dev" : ""}`}>
      <header className="room-top">
        <Link href="/" className="room-back" aria-label="Back to overview">
          {Icon.back}
          <span>Surgery reception line</span>
        </Link>
        <div className="room-status" aria-live="polite">
          <span className={`live-dot ${status}`} />
          <span>{statusText}</span>
          {status !== "idle" && <span className="room-clock">{formatClock(elapsed)}</span>}
        </div>
        <div className="room-top-right" />
      </header>

      <div className="room-body">
        <section className="stage" aria-label="Call">
          {(error || llmStatus !== "ok" || callState === "emergency" || callState === "handoff" || callState === "close") && (
            <div className="stage-banners">
              {llmStatus !== "ok" && (
                <div className="note note-warn" role="status">
                  <strong>Language model not ready ({llmStatus}).</strong> Sam will use scripted questions. Fix it in LM
                  Studio: <code>lms load qwen/qwen3-4b-2507 -y</code>
                </div>
              )}
              {error && (
                <div className="note note-danger" role="alert">
                  {error}
                </div>
              )}
              {callState === "emergency" && (
                <div className="note note-danger" role="alert">
                  <strong>Told to call 999.</strong> The caller described symptoms that need emergency care.
                </div>
              )}
              {callState === "handoff" && (
                <div className="note note-warn" role="status">
                  <strong>Passed to the team.</strong> The caller is being put through to a member of staff.
                </div>
              )}
              {callState === "close" && (
                <div className="note note-ok" role="status">
                  <strong>Request sent.</strong> The practice team will call back.
                </div>
              )}
            </div>
          )}

          <div className={`agent ${agentTalking ? "is-talking" : ""} ${status}`}>
            <div className="eq" ref={barsRef} aria-hidden="true">
              {Array.from({ length: BARS }, (_, i) => (
                <span key={i} style={{ "--i": i } as React.CSSProperties} />
              ))}
            </div>
            <div className="agent-name">
              Sam <span>Receptionist · automated assistant</span>
            </div>
            <div className="agent-state">{agentState}</div>
            <p className="caption" aria-live="polite">
              {caption}
            </p>
            {status === "live" && lastCaller && <p className="caption-you">You: {lastCaller.text}</p>}
          </div>

          <div className={`you-tile ${youTalking ? "is-talking" : ""}`} aria-label="Your microphone">
            <div className="meter" ref={meterRef} aria-hidden="true">
              {[0, 1, 2, 3, 4].map((i) => (
                <span key={i} style={{ "--i": i } as React.CSSProperties} />
              ))}
            </div>
            <div>
              <div className="you-name">You</div>
              <div className="you-state">{!active ? "Mic off" : muted ? "Muted" : youTalking ? "Talking" : "Mic on"}</div>
            </div>
          </div>

          <div className="controls" role="toolbar" aria-label="Call controls">
            <button
              className={`ctl ctl-round ${muted ? "ctl-on" : ""}`}
              onClick={toggleMute}
              disabled={status !== "live"}
              aria-pressed={muted}
              aria-label={muted ? "Unmute" : "Mute"}
              title={muted ? "Unmute" : "Mute"}
            >
              {muted ? Icon.micOff : Icon.mic}
            </button>
            {active ? (
              <button className="ctl ctl-end" onClick={() => hangupRef.current()}>
                {Icon.hangup}
                <span>Hang up</span>
              </button>
            ) : (
              <button className="ctl ctl-call" onClick={start}>
                {Icon.phone}
                <span>{status === "ended" ? "Call again" : "Call"}</span>
              </button>
            )}
          </div>
          <p className="stage-hint">Chrome, with headphones. You can talk over Sam to interrupt.</p>
        </section>

        <aside className="side" aria-label="Call details">
          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={tab === "conversation"} onClick={() => setTab("conversation")}>
              Conversation <span className="tab-count">{lines.length}</span>
            </button>
            <button role="tab" aria-selected={tab === "request"} onClick={() => setTab("request")}>
              Request <span className="tab-count">{filled}/4</span>
            </button>
          </div>

          {tab === "conversation" ? (
            <ol className="chat" ref={listRef} aria-label="Transcript">
              {lines.length === 0 ? (
                <li className="chat-empty">Everything you and Sam say appears here.</li>
              ) : (
                lines.map((l, i) => (
                  <li key={i} className={`bubble ${l.role}`}>
                    <div className="bubble-meta">
                      <span>{l.role === "caller" ? "You" : "Sam"}</span>
                      <time>{formatClock(l.at)}</time>
                    </div>
                    <div className="bubble-text">{l.text}</div>
                  </li>
                ))
              )}
            </ol>
          ) : (
            <div className="request">
              <ol className="steps-bar" aria-label="Progress">
                {STAGES.map((s, i) => (
                  <li
                    key={s}
                    className={i < stage || stage === 3 ? "done" : i === stage ? "current" : undefined}
                    aria-current={i === stage ? "step" : undefined}
                  >
                    {s}
                  </li>
                ))}
              </ol>
              <dl className="req-fields">
                {DETAIL_LABELS.map(([key, label]) => (
                  <div key={key} className={details[key] ? "filled" : undefined}>
                    <dt>{label}</dt>
                    <dd>{details[key] ? formatDetail(key, details[key]) : "Not given yet"}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
        </aside>
      </div>

      {devMode && <DevPanel entries={devLog} onClear={() => setDevLog([])} />}
      <button
        className="dev-fab"
        onClick={toggleDevMode}
        disabled={active && !devMode}
        aria-pressed={devMode}
        title={active && !devMode ? "Dev mode: turn it on between calls" : "Dev mode: what the backend does, live"}
      >
        {Icon.code}
        Dev
      </button>
    </main>
  );
}
