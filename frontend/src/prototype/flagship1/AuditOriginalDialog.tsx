/**
 * 双端加密原件审计查阅组件（遵守 ADR-0018 / ADR-0023 双向原件隐私铁幕与现代原生 <dialog> 规范）。
 *
 * - 方案 A / C 使用原生模态 <dialog>（showModal + aria-labelledby + autofocus 关闭按钮，不手动写 role="dialog" 或 Esc 监听）。
 * - 方案 B 使用内联侧边审计抽屉，共享同一份原件审计展示体。
 */

import { useEffect, useId, useRef } from "react";
import { Eye, Lock, ShieldAlert, X } from "lucide-react";
import type { AttachmentExtract, AuditEvent } from "./flagship1State";

interface OriginalBodyProps {
  attachment: AttachmentExtract;
  latestViewAudit?: AuditEvent;
}

export function AuditOriginalContent({ attachment, latestViewAudit }: OriginalBodyProps) {
  return (
    <div className="f1-audit-original-body">
      <div className="f1-privacy-curtain-banner">
        <Lock size={15} />
        <div>
          <strong>双向原件隐私铁幕已生效（需 `attachment:view_original` 权限）</strong>
          <p>
            {attachment.ownerSide === "worker"
              ? "此为 C 端零工上传的加密原图，物理禁止 B 端用工企业解密查看（B 端仅见脱敏提取片段）。"
              : "此为 B 端门店上传的考勤导出原图，含同店其他零工信息，物理禁止 C 端零工解密查看。"}
          </p>
        </div>
      </div>

      {latestViewAudit && (
        <div className="f1-audit-receipt-strip">
          <Eye size={14} />
          <span>
            已强制写入不可变审计事件 <code>{latestViewAudit.id}</code>（{latestViewAudit.timestamp} ·{" "}
            {latestViewAudit.actorLabel}）
          </span>
        </div>
      )}

      <div className="f1-mock-photo-canvas">
        <div className="f1-mock-photo-head">
          <span>{attachment.originalMockTitle}</span>
          <span className="f1-badge is-neutral">
            OCR 置信度 {Math.round(attachment.ocrConfidence * 100)}%
          </span>
        </div>
        <ul className="f1-mock-photo-lines">
          {attachment.originalMockLines.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
        {attachment.containsOtherWorkersPii && (
          <div className="f1-inline-warn-note">
            <ShieldAlert size={14} />
            <span>检测到第三方零工姓名与工时，已自动封锁 C 端解密与下载通道。</span>
          </div>
        )}
      </div>

      <div className="f1-extract-compare-box">
        <span className="f1-micro-label">对外脱敏后的附件提取片段（AttachmentExtract）</span>
        <p>{attachment.redactedSummary}</p>
      </div>
    </div>
  );
}

interface AuditOriginalDialogProps {
  attachment: AttachmentExtract | null;
  latestViewAudit?: AuditEvent;
  onClose: () => void;
}

export function AuditOriginalDialog({
  attachment,
  latestViewAudit,
  onClose,
}: AuditOriginalDialogProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (attachment && !dialog.open) {
      dialog.showModal();
    } else if (!attachment && dialog.open) {
      dialog.close();
    }
  }, [attachment]);

  return (
    <dialog
      ref={dialogRef}
      className="native-dialog f1-audit-dialog"
      aria-labelledby={titleId}
      onClose={() => {
        if (dialogRef.current) {
          dialogRef.current.returnValue = "";
        }
        onClose();
      }}
    >
      {attachment && (
        <div className="f1-audit-dialog-surface">
          <header className="f1-audit-dialog-header">
            <div>
              <h1 id={titleId} className="f1-audit-dialog-title">
                审计查阅加密原件 · {attachment.fileName}
              </h1>
              <p className="f1-audit-dialog-sub">
                附件编号 <code>{attachment.id}</code> · 严格受控解密预览
              </p>
            </div>
            <form method="dialog">
              <button
                type="submit"
                value="close"
                className="f1-icon-btn"
                aria-label="关闭原件审计弹窗"
                autoFocus
              >
                <X size={16} />
              </button>
            </form>
          </header>

          <AuditOriginalContent attachment={attachment} latestViewAudit={latestViewAudit} />
        </div>
      )}
    </dialog>
  );
}
