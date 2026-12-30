"use client";

import { useEffect, useState } from "react";

const BACKEND = process.env.NEXT_PUBLIC_BACKEND_URL ?? "http://localhost:8000";

type Stat = { p50: number | null; p95: number | null; max: number | null };
type Summary = {
  turns: number;
  target_first_audio_ms: number;
  within_target: number | null;
  stt_ms: Stat;
  agent_first_ms: Stat;
  first_audio_ms: Stat;
  turn_done_ms: Stat;
  recent_first_audio_ms: number[];
};

const CELLS: [keyof Summary, string][] = [
  ["first_audio_ms", "End of speech → first audio"],
  ["stt_ms", "Speech to text"],
  ["agent_first_ms", "Agent's first sentence"],
  ["turn_done_ms", "Whole turn"],
];

function ms(v: number | null) {
  return v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`;
}

/** Latency of recent turns (R13). Timings only: the backend keeps no caller details for this. */
export function Latency() {
  const [s, setS] = useState<Summary | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () =>
      fetch(`${BACKEND}/api/metrics/latency`)
        .then((r) => r.json() as Promise<Summary>)
        .then((v) => alive && setS(v))
        .catch(() => {});
    void load();
    const id = setInterval(load, 10_000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);

  const recent = s?.recent_first_audio_ms ?? [];
  const target = s?.target_first_audio_ms ?? 500;
  const top = Math.max(target * 2, ...recent);
  const W = 600;
  const H = 120;
  const bw = recent.length ? W / Math.max(recent.length, 20) : 0;
  const y = (v: number) => H - (Math.min(v, top) / top) * H;

  return (
    <section className="card latency" aria-labelledby="lat-title">
      <div className="card-head">
        <h2 id="lat-title">Latency</h2>
        <span className="muted small">
          {s?.turns ? (
            <>
              last {s.turns} turns since the backend started ·{" "}
              <strong style={{ color: "var(--ink)" }}>
                {s.within_target != null ? `${Math.round(s.within_target * 100)}%` : "–"}
              </strong>{" "}
              within {target} ms
            </>
          ) : (
            "no calls yet"
          )}
        </span>
      </div>
      <div className="lat-grid">
        {CELLS.map(([key, name]) => {
          const st = s?.[key] as Stat | undefined;
          return (
            <div className="lat-cell" key={key}>
              <div className="lat-name">{name}</div>
              <div className="lat-p50">{ms(st?.p50 ?? null)}</div>
              <div className="lat-p95">p95 {ms(st?.p95 ?? null)}</div>
            </div>
          );
        })}
      </div>
      <div className="lat-chart">
        <div className="muted small" style={{ marginBottom: 6 }}>
          First audio per turn, most recent on the right. Line: {target} ms target.
        </div>
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="First audio time per turn">
          {recent.map((v, i) => (
            <rect
              key={i}
              x={i * bw + 1}
              y={y(v)}
              width={Math.max(1, bw - 2)}
              height={H - y(v)}
              rx="1.5"
              fill={v <= target ? "var(--accent)" : "var(--warn)"}
            >
              <title>{ms(v)}</title>
            </rect>
          ))}
          <line x1="0" x2={W} y1={y(target)} y2={y(target)} stroke="var(--ink-3)" strokeDasharray="4 4" strokeWidth="1" />
        </svg>
      </div>
    </section>
  );
}
