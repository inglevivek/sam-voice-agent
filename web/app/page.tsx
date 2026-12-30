"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Latency } from "./latency";

const BACKEND = process.env.NEXT_PUBLIC_BACKEND_URL ?? "http://localhost:8000";

type Ready = { ready: boolean; checks: Record<string, string> };

const CHECK_LABELS: Record<string, string> = {
  vad: "Speech detection",
  stt: "Speech to text",
  tts: "Voice",
  db: "Database",
  llm: "Language model",
};

function dotClass(value: string) {
  if (value === "ok") return "dot dot-ok";
  if (!["down", "missing", "unreachable"].includes(value)) return "dot dot-warn"; // LLM reasons
  return "dot dot-bad";
}

export default function Home() {
  const [status, setStatus] = useState<Ready | null>(null);
  const [unreachable, setUnreachable] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () =>
      fetch(`${BACKEND}/readyz`)
        .then((r) => r.json() as Promise<Ready>)
        .then((s) => alive && (setStatus(s), setUnreachable(false)))
        .catch(() => alive && setUnreachable(true));
    void load();
    const id = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);

  const ready = status?.ready && !unreachable;

  return (
    <main className="page">
      <div className="home">
        <section className="home-intro">
          <h1>Take an appointment request by phone</h1>
          <p>
            Speak to the receptionist as a patient would. It takes your details, reads them back, and sends the
            request to the practice team, who call the patient back.
          </p>
          <Link href="/call" className="btn btn-primary btn-lg">
            Start a call
          </Link>
          <ol className="steps">
            <li>
              <span className="num">1</span>
              <div>
                <strong>Give your details</strong>
                <span>Name, date of birth, phone number and the reason for the appointment.</span>
              </div>
            </li>
            <li>
              <span className="num">2</span>
              <div>
                <strong>Check the read-back</strong>
                <span>Say yes if it is right, or say what to change.</span>
              </div>
            </li>
            <li>
              <span className="num">3</span>
              <div>
                <strong>Request sent</strong>
                <span>Urgent symptoms are directed to 999. You can ask for a person at any time.</span>
              </div>
            </li>
          </ol>
        </section>

        <section className="card" aria-labelledby="status-title">
          <div className="card-head">
            <h2 id="status-title">System status</h2>
            <span className="pill">
              <span className={ready ? "dot dot-ok" : status || unreachable ? "dot dot-bad" : "dot"} />
              {unreachable ? "Unreachable" : !status ? "Checking" : ready ? "Ready" : "Not ready"}
            </span>
          </div>
          {unreachable ? (
            <p className="card-body muted" role="alert" style={{ margin: 0 }}>
              The backend is not answering at {BACKEND}. Start it with <code>docker compose up -d</code>.
            </p>
          ) : (
            <ul className="checks">
              {Object.entries(CHECK_LABELS).map(([key, label]) => {
                const value = status?.checks[key];
                return (
                  <li key={key}>
                    <span className={value ? dotClass(value) : "dot"} />
                    <span className="label">{label}</span>
                    <span className="value">{value ?? "…"}</span>
                  </li>
                );
              })}
            </ul>
          )}
          {status && status.checks.llm !== "ok" && !unreachable && (
            <p className="note">
              The language model has a problem ({status.checks.llm}). Check it on the{" "}
              <Link href="/settings">settings page</Link>.
            </p>
          )}
        </section>
      </div>
      <Latency />
    </main>
  );
}
