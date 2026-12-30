"use client";

import { useCallback, useEffect, useRef, useState } from "react";

const BACKEND = process.env.NEXT_PUBLIC_BACKEND_URL ?? "http://localhost:8000";

type Req = {
  id: number;
  call_id: string;
  full_name: string;
  date_of_birth: string;
  phone: string;
  reason: string;
  status: string;
  created_at: string;
};
type Ev = { id?: number; call_id: string; kind?: string; type?: string; detail: string; created_at?: string };
type Conn = "signed-out" | "connecting" | "live" | "error";

const HANDOFF_LABEL: Record<string, string> = {
  caller_asked: "Caller asked for a person",
  repeated_failure: "Agent couldn't understand",
  unanswered_question: "Question the agent couldn't answer",
  error: "Request couldn't be saved",
};

function when(iso?: string) {
  if (!iso) return "just now";
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function label(s: string) {
  return s.replace(/_/g, " ");
}

/** Reads a server-sent event stream from fetch (EventSource can't send an Authorization header). */
async function readEvents(res: Response, onEvent: (type: string, data: unknown) => void) {
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buf += value;
    let cut;
    while ((cut = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, cut);
      buf = buf.slice(cut + 2);
      const type = /^event: (.*)$/m.exec(block)?.[1];
      const data = /^data: (.*)$/m.exec(block)?.[1];
      if (type && data) onEvent(type, JSON.parse(data));
    }
  }
}

export default function StaffPage() {
  const [token, setToken] = useState("");
  const [draft, setDraft] = useState("");
  const [conn, setConn] = useState<Conn>("signed-out");
  const [problem, setProblem] = useState<string | null>(null);
  const [requests, setRequests] = useState<Req[]>([]);
  const [alerts, setAlerts] = useState<Ev[]>([]);
  const [handoffs, setHandoffs] = useState<Ev[]>([]);
  const [active, setActive] = useState(0);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const saved = sessionStorage.getItem("staffToken");
    if (saved) setToken(saved);
  }, []);

  const get = useCallback(
    async (path: string) => {
      const r = await fetch(`${BACKEND}${path}`, { headers: { Authorization: `Bearer ${token}` } });
      const body = await r.json();
      if (!r.ok) throw new Error(body?.error?.message ?? `HTTP ${r.status}`);
      return body.data;
    },
    [token],
  );

  const loadRequests = useCallback(async () => setRequests(await get("/api/staff/requests?pageSize=50")), [get]);

  function flash(key: string) {
    setFresh((s) => new Set(s).add(key));
    setTimeout(() => setFresh((s) => ((s = new Set(s)), s.delete(key), s)), 6000);
  }

  useEffect(() => {
    if (!token) return;
    const abort = new AbortController();
    abortRef.current = abort;
    setConn("connecting");
    setProblem(null);
    (async () => {
      try {
        const [r, a, h] = await Promise.all([
          get("/api/staff/requests?pageSize=50"),
          get("/api/staff/alerts?pageSize=20"),
          get("/api/staff/handoffs?pageSize=20"),
        ]);
        setRequests(r);
        setAlerts(a);
        setHandoffs(h);
      } catch (e) {
        // Lists need Postgres; the live feed works without it.
        setProblem(e instanceof Error ? e.message : String(e));
      }
      try {
        const res = await fetch(`${BACKEND}/api/staff/events`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: abort.signal,
        });
        if (res.status === 401) {
          sessionStorage.removeItem("staffToken");
          setToken("");
          setConn("signed-out");
          setProblem("That staff token was not accepted.");
          return;
        }
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setConn("live");
        await readEvents(res, (type, data) => {
          const ev = data as Ev & { active?: number; id?: number };
          if (type === "calls") setActive(ev.active ?? 0);
          else if (type === "alert") {
            setAlerts((prev) => [ev, ...prev]);
            flash(`alert-${ev.id ?? ev.call_id}`);
          } else if (type === "handoff") {
            setHandoffs((prev) => [ev, ...prev]);
            flash(`handoff-${ev.id ?? ev.call_id}`);
          } else if (type === "request") {
            void loadRequests().catch(() => {});
            flash(`request-${ev.id}`);
          }
        });
        if (!abort.signal.aborted) setConn("error");
      } catch (e) {
        if (!abort.signal.aborted) {
          setConn("error");
          setProblem(`Live feed lost: ${e instanceof Error ? e.message : String(e)}`);
        }
      }
    })();
    return () => abort.abort();
  }, [token, get, loadRequests]);

  function signIn(e: React.FormEvent) {
    e.preventDefault();
    if (!draft.trim()) return;
    sessionStorage.setItem("staffToken", draft.trim());
    setToken(draft.trim());
    setDraft("");
  }

  function signOut() {
    abortRef.current?.abort();
    sessionStorage.removeItem("staffToken");
    setToken("");
    setConn("signed-out");
    setRequests([]);
    setAlerts([]);
    setHandoffs([]);
  }

  if (!token) {
    return (
      <main className="page">
        <form className="card staff-signin" onSubmit={signIn}>
          <div className="card-head">
            <h2>Staff screen</h2>
          </div>
          <div className="card-body">
            <p className="muted small" style={{ marginTop: 0 }}>
              Enter the staff token (<code>STAFF_TOKEN</code> in <code>.env</code>). It stays in this tab only.
            </p>
            {problem && (
              <p className="banner banner-danger" role="alert">
                {problem}
              </p>
            )}
            <label className="visually-hidden" htmlFor="token">
              Staff token
            </label>
            <input
              id="token"
              className="input"
              type="password"
              autoComplete="off"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="Staff token"
            />
            <button className="btn btn-primary" type="submit" style={{ marginTop: 12 }}>
              Open staff screen
            </button>
          </div>
        </form>
      </main>
    );
  }

  return (
    <main className="page">
      <div className="staff-head">
        <div>
          <h1>Staff screen</h1>
          <p className="muted small" style={{ margin: "4px 0 0" }}>
            Red-flag alerts, handoffs and appointment requests from the phone line, live.
          </p>
        </div>
        <div className="staff-head-right">
          <span className="pill">
            <span className={conn === "live" ? "dot dot-ok" : conn === "connecting" ? "dot dot-warn" : "dot dot-bad"} />
            {conn === "live" ? "Live" : conn === "connecting" ? "Connecting" : "Disconnected"}
          </span>
          <span className="pill">
            <span className={active ? "dot dot-live" : "dot"} />
            {active} {active === 1 ? "call" : "calls"} now
          </span>
          <button className="btn btn-quiet btn-sm" onClick={signOut}>
            Sign out
          </button>
        </div>
      </div>
      {problem && (
        <div className="banner banner-warn" role="status" style={{ marginBottom: 16 }}>
          {problem}
        </div>
      )}

      <div className="staff-grid">
        <section className="card" aria-labelledby="alerts-title">
          <div className="card-head">
            <h2 id="alerts-title">Red-flag alerts</h2>
            <span className="muted small">{alerts.length}</span>
          </div>
          <ul className="feed">
            {alerts.length === 0 && <li className="feed-empty">No alerts.</li>}
            {alerts.map((a, i) => (
              <li key={a.id ?? `live-${i}`} className={`feed-item alert ${fresh.has(`alert-${a.id ?? a.call_id}`) ? "fresh" : ""}`}>
                <span className="dot dot-bad" />
                <div>
                  <strong>{label(a.detail)}</strong>
                  <span className="muted small"> · possible emergency · {when(a.created_at)}</span>
                  <div className="feed-call">Call {a.call_id.slice(0, 8)}</div>
                </div>
              </li>
            ))}
          </ul>
        </section>

        <section className="card" aria-labelledby="handoffs-title">
          <div className="card-head">
            <h2 id="handoffs-title">Handoffs</h2>
            <span className="muted small">{handoffs.length}</span>
          </div>
          <ul className="feed">
            {handoffs.length === 0 && <li className="feed-empty">No handoffs.</li>}
            {handoffs.map((h, i) => (
              <li
                key={h.id ?? `live-${i}`}
                className={`feed-item ${fresh.has(`handoff-${h.id ?? h.call_id}`) ? "fresh" : ""}`}
              >
                <span className="dot dot-warn" />
                <div>
                  <strong>{HANDOFF_LABEL[h.detail] ?? label(h.detail)}</strong>
                  <span className="muted small"> · {when(h.created_at)}</span>
                  <div className="feed-call">Call {h.call_id.slice(0, 8)}</div>
                </div>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <section className="card" aria-labelledby="requests-title" style={{ marginTop: 24 }}>
        <div className="card-head">
          <h2 id="requests-title">Appointment requests</h2>
          <span className="muted small">{requests.length} most recent</span>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Received</th>
                <th>Name</th>
                <th>Date of birth</th>
                <th>Phone</th>
                <th>Reason</th>
              </tr>
            </thead>
            <tbody>
              {requests.length === 0 && (
                <tr>
                  <td colSpan={5} className="feed-empty">
                    No requests yet.
                  </td>
                </tr>
              )}
              {requests.map((r) => (
                <tr key={r.id} className={fresh.has(`request-${r.id}`) ? "fresh" : undefined}>
                  <td className="nowrap">
                    {new Date(r.created_at).toLocaleString("en-GB", { dateStyle: "short", timeStyle: "short" })}
                  </td>
                  <td>{r.full_name}</td>
                  <td className="nowrap">
                    {new Date(r.date_of_birth + "T00:00:00").toLocaleDateString("en-GB", {
                      day: "numeric",
                      month: "short",
                      year: "numeric",
                    })}
                  </td>
                  <td className="mono">{r.phone}</td>
                  <td>{r.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </main>
  );
}
