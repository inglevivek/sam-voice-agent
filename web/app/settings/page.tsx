"use client";

import { useCallback, useEffect, useState } from "react";

const BACKEND = process.env.NEXT_PUBLIC_BACKEND_URL ?? "http://localhost:8000";

type Provider = "lm_studio" | "groq";
type Llm = {
  provider: Provider;
  groqModel: string;
  groqModels: string[];
  groqKeySet: boolean;
  localModel: string;
  localModels: { id: string; name: string; sizeBytes: number | null; loaded: boolean }[];
  status: Record<Provider, string>;
};
type Test = { ok: boolean; ms?: number; reply?: string; message?: string; status?: string };

const NAMES: Record<Provider, string> = { lm_studio: "LM Studio", groq: "Groq" };
const MODEL_NAMES: Record<string, string> = {
  "openai/gpt-oss-120b": "GPT-OSS 120B (more capable)",
  "openai/gpt-oss-20b": "GPT-OSS 20B (faster)",
};

export default function SettingsPage() {
  const [token, setToken] = useState("");
  const [draft, setDraft] = useState("");
  const [llm, setLlm] = useState<Llm | null>(null);
  const [provider, setProvider] = useState<Provider>("lm_studio");
  const [model, setModel] = useState("");
  const [localModel, setLocalModel] = useState("");
  const [busy, setBusy] = useState<"" | "save" | "test">("");
  const [problem, setProblem] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [test, setTest] = useState<Test | null>(null);

  const api = useCallback(async (key: string, path: string, init?: RequestInit) => {
    const r = await fetch(`${BACKEND}/api/settings${path}`, {
      ...init,
      headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    });
    const body = await r.json();
    if (r.status === 401) {
      sessionStorage.removeItem("staffToken");
      setToken("");
      setLlm(null);
      throw new Error("That staff token was not accepted.");
    }
    if (!r.ok) throw new Error(body?.error?.message ?? `HTTP ${r.status}`);
    return body;
  }, []);

  const show = useCallback((v: Llm) => {
    setLlm(v);
    setProvider(v.provider);
    setModel(v.groqModel);
    setLocalModel(v.localModel);
  }, []);

  useEffect(() => setToken(sessionStorage.getItem("staffToken") ?? ""), []);

  useEffect(() => {
    if (!token) return;
    setProblem(null);
    api(token, "/llm")
      .then((v) => {
        sessionStorage.setItem("staffToken", token);
        show(v);
      })
      .catch((e) => setProblem(e instanceof Error ? e.message : String(e)));
  }, [token, api, show]);

  async function run(kind: "save" | "test", work: () => Promise<void>) {
    setBusy(kind);
    setProblem(null);
    setTest(null);
    setSaved(false);
    try {
      await work();
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }

  function save(e: React.FormEvent) {
    e.preventDefault();
    void run("save", async () => {
      const body = JSON.stringify({ provider, groqModel: model, localModel });
      show(await api(token, "/llm", { method: "PUT", body }));
      setSaved(true);
    });
  }

  if (!token) {
    return (
      <main className="page">
        <form
          className="card staff-signin"
          onSubmit={(e) => {
            e.preventDefault();
            setToken(draft.trim());
            setDraft("");
          }}
        >
          <div className="card-head">
            <h2>Settings</h2>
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
              Open settings
            </button>
          </div>
        </form>
      </main>
    );
  }

  const localChanged = llm !== null && localModel !== llm.localModel;
  const changed = llm !== null && (provider !== llm.provider || model !== llm.groqModel || localChanged);
  const dot = (s: string) => (s === "ok" ? "dot dot-ok" : "dot dot-warn");

  return (
    <main className="page settings">
      <h1>Settings</h1>
      {problem && (
        <p className="banner banner-danger" role="alert">
          {problem}
        </p>
      )}
      {!llm && !problem && <p className="muted">Loading…</p>}
      {llm && (
        <form className="card" onSubmit={save}>
          <div className="card-head">
            <h2>Language model</h2>
            <span className="pill">
              <span className={dot(llm.status[llm.provider])} />
              In use: {NAMES[llm.provider]}
            </span>
          </div>
          <fieldset className="card-body choices">
            <legend className="visually-hidden">Provider</legend>
            {(["lm_studio", "groq"] as const).map((p) => (
              <label key={p} className="choice">
                <input
                  type="radio"
                  name="provider"
                  checked={provider === p}
                  disabled={p === "groq" && !llm.groqKeySet}
                  onChange={() => setProvider(p)}
                />
                <span>
                  <strong>{NAMES[p]}</strong>
                  <span className="muted small">
                    {p === "lm_studio" ? `Runs on this computer. ${llm.localModel}` : "Runs in Groq's cloud."}
                  </span>
                </span>
                <span className="choice-status small">
                  <span className={dot(llm.status[p])} />
                  {llm.status[p] === "ok" ? "Ready" : llm.status[p]}
                </span>
              </label>
            ))}
            {!llm.groqKeySet && (
              <p className="banner banner-warn">
                To use Groq, set <code>GROQ_API_KEY</code> in <code>.env</code>, then run{" "}
                <code>docker compose up -d</code>.
              </p>
            )}
            {provider === "lm_studio" && (
              <>
                <label className="small" htmlFor="local-model">
                  LM Studio model
                </label>
                <select
                  id="local-model"
                  className="input"
                  value={localModel}
                  disabled={busy !== ""}
                  onChange={(e) => setLocalModel(e.target.value)}
                >
                  {!llm.localModels.some((m) => m.id === llm.localModel) && (
                    <option value={llm.localModel}>{llm.localModel} (not found in LM Studio)</option>
                  )}
                  {llm.localModels.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name}
                      {m.sizeBytes ? `, ${(m.sizeBytes / 1e9).toFixed(1)} GB` : ""}
                      {m.loaded ? " (loaded)" : ""}
                    </option>
                  ))}
                </select>
                <p className="muted small" style={{ margin: 0 }}>
                  {localChanged
                    ? "Saving loads this model in LM Studio and unloads the current one. It can take a minute or more."
                    : "Lists every language model downloaded in LM Studio. Reload this page after downloading another."}
                </p>
              </>
            )}
            {provider === "groq" && (
              <>
                <label className="small" htmlFor="model">
                  Groq model
                </label>
                <select id="model" className="input" value={model} onChange={(e) => setModel(e.target.value)}>
                  {llm.groqModels.map((m) => (
                    <option key={m} value={m}>
                      {MODEL_NAMES[m] ?? m}
                    </option>
                  ))}
                </select>
                <p className="banner banner-warn">
                  With Groq, what callers say is sent to Groq&apos;s servers, including names, dates of birth, phone
                  numbers and symptoms. If Groq fails or reaches its rate limit, LM Studio answers instead.
                </p>
              </>
            )}
            <div className="choice-actions">
              <button className="btn btn-primary" type="submit" disabled={!changed || busy !== ""}>
                {busy === "save" ? (localChanged ? "Loading model…" : "Saving…") : "Save"}
              </button>
              <button
                className="btn btn-quiet"
                type="button"
                disabled={changed || busy !== ""}
                title={changed ? "Save first" : undefined}
                onClick={() => void run("test", async () => setTest(await api(token, "/llm/test", { method: "POST" })))}
              >
                {busy === "test" ? "Testing…" : `Test ${NAMES[llm.provider]}`}
              </button>
            </div>
            <div role="status">
              {saved && !changed && <p className="banner banner-ok">Saved. It applies from the caller&apos;s next words.</p>}
              {test?.ok && (
                <p className="banner banner-ok">
                  <strong>Replied in {((test.ms ?? 0) / 1000).toFixed(1)} s</strong>
                  {test.reply}
                </p>
              )}
              {test && !test.ok && (
                <p className="banner banner-danger">
                  <strong>The test failed</strong>
                  {test.status && test.status !== "ok" ? test.status : test.message}
                </p>
              )}
            </div>
          </fieldset>
        </form>
      )}
    </main>
  );
}
