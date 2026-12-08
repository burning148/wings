import { useCallback, useEffect, useState } from "react";
import {
  fetchHealthz,
  fetchReadyz,
  type HealthzResponse,
  type ReadyzResponse,
} from "./api/client";
import "./App.css";

interface ProbeSnapshot {
  healthz: HealthzResponse | null;
  readyz: ReadyzResponse | null;
  readyzHttpStatus: number | null;
  error: string | null;
}

export function App() {
  const [snapshot, setSnapshot] = useState<ProbeSnapshot>({
    healthz: null,
    readyz: null,
    readyzHttpStatus: null,
    error: null,
  });
  const [loading, setLoading] = useState<boolean>(true);

  const loadProbes = useCallback(async () => {
    setLoading(true);
    try {
      const [healthz, readyzRes] = await Promise.all([
        fetchHealthz(),
        fetchReadyz(),
      ]);
      setSnapshot({
        healthz,
        readyz: readyzRes.payload,
        readyzHttpStatus: readyzRes.httpStatus,
        error: null,
      });
    } catch (err) {
      setSnapshot((prev) => ({
        ...prev,
        error: err instanceof Error ? err.message : "探针请求失败",
      }));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadProbes();
  }, [loadProbes]);

  const isHealthy = snapshot.healthz?.status === "ok";
  const isReady =
    snapshot.readyz?.status === "ready" && snapshot.readyzHttpStatus === 200;

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <h1>Wings 灵活用工合规预审与服务工单工作台</h1>
          <p className="subtitle">
            Phase 1 Walking Skeleton · 同源静态托管与探针运行状态
          </p>
        </div>
        <button
          type="button"
          className="refresh-btn"
          onClick={() => void loadProbes()}
          disabled={loading}
        >
          {loading ? "检测中..." : "刷新探针"}
        </button>
      </header>

      {snapshot.error ? (
        <div className="error-banner" role="alert">
          探针请求异常：{snapshot.error}
        </div>
      ) : null}

      <section className="grid">
        <article className="card">
          <div className="card-header">
            <h2>Liveness Probe (/healthz)</h2>
            <span
              className={`badge ${
                snapshot.healthz
                  ? isHealthy
                    ? "badge-ok"
                    : "badge-fail"
                  : "badge-neutral"
              }`}
            >
              {snapshot.healthz ? snapshot.healthz.status : "loading"}
            </span>
          </div>
          <ul className="kv-list">
            <li className="kv-row">
              <span className="kv-key">service</span>
              <span className="kv-val">{snapshot.healthz?.service ?? "-"}</span>
            </li>
            <li className="kv-row">
              <span className="kv-key">app_env</span>
              <span className="kv-val">{snapshot.healthz?.app_env ?? "-"}</span>
            </li>
            <li className="kv-row">
              <span className="kv-key">version</span>
              <span className="kv-val">{snapshot.healthz?.version ?? "-"}</span>
            </li>
          </ul>
        </article>

        <article className="card">
          <div className="card-header">
            <h2>Readiness Probe (/readyz)</h2>
            <span
              className={`badge ${
                snapshot.readyz
                  ? isReady
                    ? "badge-ok"
                    : "badge-fail"
                  : "badge-neutral"
              }`}
            >
              {snapshot.readyz
                ? `${snapshot.readyz.status} (${snapshot.readyzHttpStatus})`
                : "loading"}
            </span>
          </div>
          <ul className="kv-list">
            {snapshot.readyz
              ? Object.entries(snapshot.readyz.checks).map(([key, item]) => (
                  <li key={key} className="kv-row">
                    <span className="kv-key">{key}</span>
                    <span className="kv-val">
                      {item.ok ? "OK" : "FAIL"} · {item.detail}
                    </span>
                  </li>
                ))
              : (
                  <li className="kv-row">
                    <span className="kv-key">checks</span>
                    <span className="kv-val">-</span>
                  </li>
                )}
          </ul>
        </article>
      </section>
    </main>
  );
}

export default App;
