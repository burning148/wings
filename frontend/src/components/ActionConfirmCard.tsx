import type { WorkspaceActionConfirm } from "../api/workspace";

interface ActionConfirmCardProps {
  confirm: WorkspaceActionConfirm;
  resolving?: boolean;
  disabled?: boolean;
  onConfirm: () => void;
}

export function ActionConfirmCard({
  confirm,
  resolving = false,
  disabled = false,
  onConfirm,
}: ActionConfirmCardProps) {
  return (
    <div
      className="ws-inline-confirm-card"
      data-testid={`action-confirm-card-${confirm.kind}`}
      data-confirm-id={confirm.id}
    >
      <div>
        <strong>{confirm.title}</strong>
        <p>{confirm.description}</p>
      </div>
      {confirm.resolved ? (
        <span className="ws-resolved-note" data-testid="action-confirm-resolved">
          已执行
        </span>
      ) : (
        <button
          type="button"
          className="ws-btn-primary"
          data-testid={`action-confirm-btn-${confirm.kind}`}
          disabled={disabled || resolving}
          onClick={onConfirm}
        >
          {resolving ? "正在执行..." : confirm.confirm_label}
        </button>
      )}
    </div>
  );
}
