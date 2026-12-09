import { useEffect, useState } from "react";
import {
  exportBulkRegressionDrafts,
  exportCaseRegressionDraft,
  type ActorRole,
  type EntityType,
  type HighSignalCategory,
  type RegressionExportResponse,
} from "../api/client";

export type RegressionExportTarget =
  | {
      mode: "single";
      entityType: EntityType;
      entityId: string;
    }
  | {
      mode: "bulk";
      entityType?: EntityType;
      highSignalCategory?: HighSignalCategory;
      deduplicateByFailureMode?: boolean;
    };

interface RegressionExportModalProps {
  target: RegressionExportTarget | null;
  actorRole: ActorRole;
  accessToken: string;
  onClose: () => void;
  onNotify: (message: string, tone?: "ok" | "warn" | "danger") => void;
}

export function RegressionExportModal({
  target,
  actorRole,
  accessToken,
  onClose,
  onNotify,
}: RegressionExportModalProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<RegressionExportResponse | null>(null);

  useEffect(() => {
    if (!target) {
      setData(null);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);

    const request =
      target.mode === "single"
        ? exportCaseRegressionDraft(actorRole, target.entityType, target.entityId, accessToken)
        : exportBulkRegressionDrafts(actorRole, {
            highSignalOnly: true,
            entityType: target.entityType,
            highSignalCategory: target.highSignalCategory,
            deduplicateByFailureMode: target.deduplicateByFailureMode,
            accessToken,
          });

    void request.then((res) => {
      if (cancelled) {
        return;
      }
      setLoading(false);
      if (!res.ok || !res.data) {
        setData(null);
        setError(res.errorDetail ?? "导出回归 JSONL 失败");
        return;
      }
      setData(res.data);
    });

    return () => {
      cancelled = true;
    };
  }, [accessToken, actorRole, target]);

  if (!target) {
    return null;
  }

  const handleCopy = async () => {
    if (!data?.jsonl) {
      return;
    }
    try {
      await navigator.clipboard.writeText(data.jsonl);
      onNotify("已复制脱敏冻结快照 JSONL 回归用例草稿到剪贴板", "ok");
    } catch {
      onNotify("浏览器禁止自动写入剪贴板，请直接选中预览区 JSONL 复制", "warn");
    }
  };

  const handleDownload = () => {
    if (!data) {
      return;
    }
    const blob = new Blob([data.jsonl ? `${data.jsonl}\n` : ""], {
      type: "application/x-ndjson;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = data.filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    onNotify(`已下载回归用例草稿 ${data.filename}`, "ok");
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="导出冻结脱敏快照回归 JSONL"
      data-testid="regression-export-modal"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div className="modal-box">
        <div className="card-header">
          <div className="flex items-center gap-8 wrap">
            <strong>导出高信号回归用例草稿（标准 JSONL）</strong>
            {data ? (
              <span className="badge badge-low" data-testid="regression-export-pii-badge">
                ✓ PiiRedactor 二次复检 0 明文 PII
              </span>
            ) : null}
          </div>
          <button
            type="button"
            className="btn-xs"
            data-testid="regression-export-close-btn"
            onClick={onClose}
          >
            关闭
          </button>
        </div>

        <div className="card-body scroll-y" style={{ maxHeight: "76vh" }}>
          <div className="alert-banner alert-info" style={{ marginBottom: 12 }}>
            <strong>两层漏斗回流（ADR-0006）</strong>
            <span>
              已冻结脱敏后的工具只读返回快照（<code>frozen_tool_snapshots</code>）与版本五元组，100%
              兼容 <code>evals/datasets/regressions/</code>，经 PR Review 后晋升入 L1 回归门禁集。
            </span>
          </div>

          {loading ? (
            <div className="muted" style={{ padding: 16 }}>
              正在冻结工具快照并执行 PII 二次脱敏校验...
            </div>
          ) : error ? (
            <div className="alert-banner alert-danger">{error}</div>
          ) : data ? (
            <div className="flex-col gap-12">
              <div className="flex items-center justify-between gap-8 wrap">
                <div className="flex items-center gap-6 wrap">
                  <span className="badge badge-signal" data-testid="regression-export-count">
                    共 {data.total_records} 条回归草稿
                  </span>
                  <span className="badge badge-neutral mono">{data.filename}</span>
                </div>
                <div className="flex items-center gap-6">
                  <button
                    type="button"
                    className="btn-sm"
                    data-testid="regression-copy-btn"
                    disabled={!data.jsonl}
                    onClick={() => void handleCopy()}
                  >
                    复制 JSONL 草稿
                  </button>
                  <button
                    type="button"
                    className="btn-primary btn-sm"
                    data-testid="regression-download-btn"
                    disabled={!data.jsonl}
                    onClick={handleDownload}
                  >
                    下载 .jsonl 文件
                  </button>
                </div>
              </div>

              {data.records.length > 0 ? (
                <div className="card">
                  <div className="card-header">
                    <span>版本归因五元组与快照元数据预览</span>
                    <span className="muted">{data.records.length} 项</span>
                  </div>
                  <div className="card-body flex-col gap-8">
                    {data.records.map((rec) => (
                      <div
                        key={rec.case_id}
                        className="ev-card verified"
                        data-testid="regression-preview-item"
                        style={{ marginBottom: 0 }}
                      >
                        <div className="flex items-center justify-between gap-6 wrap">
                          <div className="flex items-center gap-6 wrap">
                            <strong className="mono">{rec.case_id}</strong>
                            <span className="badge badge-signal">
                              {rec.source_high_signal_category}
                            </span>
                            {rec.failure_mode_key ? (
                              <span className="badge badge-neutral mono">
                                {rec.failure_mode_key}
                              </span>
                            ) : null}
                          </div>
                          <span className="badge badge-low">
                            冻结工具快照: {rec.snapshot_count} 条
                          </span>
                        </div>
                        <div className="ev-kv">
                          <span className="muted">git_sha：</span>
                          <span className="mono">{rec.attribution.git_sha}</span>
                          <span className="muted">prompt_version：</span>
                          <span className="mono">{rec.attribution.prompt_version}</span>
                          <span className="muted">rule_set_version：</span>
                          <span className="mono">{rec.attribution.rule_set_version}</span>
                          <span className="muted">model_provider / model_id：</span>
                          <span className="mono">
                            {rec.attribution.model_provider} / {rec.attribution.model_id}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="alert-banner alert-warn">当前筛选条件下暂无可导出的高信号单据。</div>
              )}

              <div className="card">
                <div className="card-header">
                  <span>标准 JSONL 输出预览（单行一条，可直接提交至 evals/datasets/regressions/）</span>
                  <span className="mono muted">{data.jsonl.length} 字符</span>
                </div>
                <div className="card-body" style={{ padding: 0 }}>
                  <pre className="code-view" data-testid="regression-export-jsonl">
                    {data.jsonl || "# 当前无符合条件的记录"}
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
