import { useEffect, useState } from "react";
import {
  fetchPromptProvenance,
  type ActorRole,
  type PromptProvenanceDetail,
} from "../api/client";

interface PromptProvenanceModalProps {
  promptVersion: string | null;
  actorRole: ActorRole;
  accessToken: string;
  onClose: () => void;
}

const UNTRUSTED_DELIMITERS = [
  "<untrusted_worker_message>",
  "</untrusted_worker_message>",
  "<untrusted_client_submission>",
  "</untrusted_client_submission>",
];

export function PromptProvenanceModal({
  promptVersion,
  actorRole,
  accessToken,
  onClose,
}: PromptProvenanceModalProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<PromptProvenanceDetail | null>(null);

  useEffect(() => {
    if (!promptVersion) {
      setData(null);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    void fetchPromptProvenance(actorRole, promptVersion, accessToken).then((res) => {
      if (cancelled) {
        return;
      }
      setLoading(false);
      if (!res.ok || !res.data) {
        setData(null);
        setError(res.errorDetail ?? `无法获取 Prompt 版本 ${promptVersion}`);
        return;
      }
      setData(res.data);
    });
    return () => {
      cancelled = true;
    };
  }, [accessToken, actorRole, promptVersion]);

  if (!promptVersion) {
    return null;
  }

  const detectedDelimiters = data
    ? UNTRUSTED_DELIMITERS.filter((tag) => data.system_prompt.includes(tag))
    : [];

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Git Prompt 只读溯源"
      data-testid="prompt-provenance-modal"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div className="modal-box">
        <div className="card-header">
          <div className="flex items-center gap-8 wrap">
            <strong>Prompt 版本只读溯源</strong>
            <code className="badge badge-neutral mono" data-testid="prompt-modal-version">
              {promptVersion}
            </code>
            <span className="badge badge-low">Git 唯一真相源 · 只读</span>
          </div>
          <button
            type="button"
            className="btn-xs"
            data-testid="prompt-modal-close-btn"
            onClick={onClose}
          >
            关闭
          </button>
        </div>

        <div className="card-body scroll-y" style={{ maxHeight: "74vh" }}>
          <div className="alert-banner alert-info" style={{ marginBottom: 12 }}>
            <strong>只读溯源模式（禁止在线编辑 / 热更）</strong>
            <span>
              所有 System Prompt 均以 Code-as-Config 托管于 Git 仓库 <code>config/prompts/</code>
              ，启动时计算不可变 SHA-256 指纹并绑定每条 AgentRunTrace。
            </span>
          </div>

          {loading ? (
            <div className="muted" style={{ padding: 16 }}>
              正在从 Git Prompt 注册表加载只读快照...
            </div>
          ) : error ? (
            <div className="alert-banner alert-danger">{error}</div>
          ) : data ? (
            <div className="flex-col gap-12">
              <div className="card">
                <div className="card-header">
                  <span>版本元数据与内容指纹</span>
                  <span className="mono muted">{data.source_file}</span>
                </div>
                <div className="card-body">
                  <div className="ev-kv" style={{ marginTop: 0, paddingTop: 0, borderTop: "none" }}>
                    <span className="muted">Prompt 标识：</span>
                    <span className="mono" data-testid="prompt-modal-key">
                      {data.name} ({data.version}) · key={data.key}
                    </span>
                    <span className="muted">版本指纹：</span>
                    <span className="mono">{data.prompt_version}</span>
                    <span className="muted">SHA-256 全文指纹：</span>
                    <span className="mono" data-testid="prompt-modal-sha256" style={{ wordBreak: "break-all" }}>
                      {data.content_sha256}
                    </span>
                    <span className="muted">用途说明：</span>
                    <span>{data.description}</span>
                    <span className="muted">不可信输入隔离分隔符：</span>
                    <span className="flex gap-4 wrap" data-testid="prompt-modal-delimiters">
                      {detectedDelimiters.length > 0 ? (
                        detectedDelimiters.map((tag) => (
                          <code key={tag} className="badge badge-medium mono">
                            {tag}
                          </code>
                        ))
                      ) : (
                        <span className="muted">无显式标签</span>
                      )}
                    </span>
                  </div>
                </div>
              </div>

              <div className="card">
                <div className="card-header">
                  <span>当轮确切 System Prompt 全文（严格只读）</span>
                  <span className="muted mono">{data.system_prompt.length} 字符</span>
                </div>
                <div className="card-body" style={{ padding: 0 }}>
                  <pre className="code-view" data-testid="prompt-modal-content">
                    {data.system_prompt}
                  </pre>
                </div>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
