"use client";

import { useEffect, useRef, useState } from "react";

// One thing that happened during the call: from the backend (dev events) or from this browser.
export type DevEntry = {
  t_ms: number;
  kind: string;
  message: string;
  data?: Record<string, unknown>;
};

const KINDS = ["speech", "stt", "llm", "tool", "agent", "tts", "db", "call", "browser"] as const;

const KIND_HELP: Record<string, string> = {
  speech: "Voice activity detection: when you stopped speaking",
  stt: "Speech to text (Parakeet)",
  llm: "Requests to the language model (LM Studio) and its raw replies",
  tool: "Tools the agent called and what they returned",
  agent: "Agent decisions made in code (red flags, read-back, fallback)",
  tts: "Text to speech (Piper), one line per sentence",
  db: "Database writes (Postgres)",
  call: "Turn timings, interruptions, hang-up",
  browser: "This page: connection, microphone, audio",
};

function pretty(data: Record<string, unknown>) {
  // The LLM's raw reply arrives as a JSON string: show it as an object.
  const out: Record<string, unknown> = { ...data };
  if (typeof out.json === "string") {
    try {
      out.json = JSON.parse(out.json);
    } catch {
      /* keep the raw text */
    }
  }
  return JSON.stringify(out, null, 2);
}

function formatTime(ms: number) {
  return `${(ms / 1000).toFixed(2)}s`;
}

export function DevPanel({ entries, onClear }: { entries: DevEntry[]; onClear: () => void }) {
  const [hidden, setHidden] = useState<Set<string>>(new Set(["tts"]));
  const [follow, setFollow] = useState(true);
  const listRef = useRef<HTMLOListElement>(null);
  const shown = entries.filter((e) => !hidden.has(e.kind));

  useEffect(() => {
    if (follow) listRef.current?.scrollTo({ top: listRef.current.scrollHeight });
  }, [shown.length, follow]);

  function toggle(kind: string) {
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });
  }

  const counts = entries.reduce<Record<string, number>>((acc, e) => ((acc[e.kind] = (acc[e.kind] ?? 0) + 1), acc), {});

  return (
    <section className="card dev" aria-labelledby="dev-title">
      <div className="card-head">
        <h2 id="dev-title">Dev log</h2>
        <div className="dev-tools">
          <label className="small muted">
            <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> Follow
          </label>
          <button className="btn btn-quiet btn-sm" onClick={onClear} disabled={!entries.length}>
            Clear
          </button>
        </div>
      </div>
      <div className="dev-filters" role="group" aria-label="Show event kinds">
        {KINDS.map((k) => (
          <button
            key={k}
            className={`chip kind-${k}`}
            aria-pressed={!hidden.has(k)}
            title={KIND_HELP[k]}
            onClick={() => toggle(k)}
          >
            {k}
            <span className="chip-count">{counts[k] ?? 0}</span>
          </button>
        ))}
      </div>
      <ol className="dev-list" ref={listRef}>
        {shown.length === 0 ? (
          <li className="empty-state">Start a call to see what the backend does.</li>
        ) : (
          shown.map((e, i) => {
            const data = e.data && Object.keys(e.data).length ? e.data : null;
            return (
              <li key={i} className="dev-row">
                <span className="dev-time">{formatTime(e.t_ms)}</span>
                <span className={`dev-kind kind-${e.kind}`}>{e.kind}</span>
                <div className="dev-body">
                  {data ? (
                    <details>
                      <summary>{e.message}</summary>
                      <pre>{pretty(data)}</pre>
                    </details>
                  ) : (
                    <span>{e.message}</span>
                  )}
                </div>
              </li>
            );
          })
        )}
      </ol>
    </section>
  );
}
