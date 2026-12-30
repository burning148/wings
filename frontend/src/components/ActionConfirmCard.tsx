import { useState } from "react";
import type { ResolveThreadActionRequest, WorkspaceActionConfirm } from "../api/workspace";
import { LedgerProposalFields } from "./LedgerProposalFields";
import { proposalFlags, type ProposalEdits } from "./ledgerProposal";

interface ActionConfirmCardProps {
  confirm: WorkspaceActionConfirm;
  resolving?: boolean;
  disabled?: boolean;
  onConfirm: (payload?: ResolveThreadActionRequest) => void;
}

const resolutions = { pending: "待审批", approved: "已执行", rejected: "已拒绝", cancelled: "已取消" };

export function ActionConfirmCard({
  confirm,
  resolving = false,
  disabled = false,
  onConfirm,
}: ActionConfirmCardProps) {
  const [edits, setEdits] = useState<ProposalEdits>({});
  const [note, setNote] = useState("");
  const proposal = confirm.proposal;
  const noteRequired = Boolean(proposal && proposalFlags(proposal, edits).length);
  const blocked = disabled || resolving;

  return (
    <div
      className="ws-inline-confirm-card"
      data-testid={`action-confirm-card-${confirm.kind}`}
      data-confirm-id={confirm.id}
    >
      <div>
        {proposal ? (
          <LedgerProposalFields
            proposal={proposal}
            edits={confirm.resolved ? {} : edits}
            disabled={blocked}
            onEdit={confirm.resolved ? undefined : (field, value) => {
              setEdits((previous) => ({ ...previous, [field]: value }));
            }}
          />
        ) : (
          <>
            <strong>{confirm.title}</strong>
            <p>{confirm.description}</p>
          </>
        )}
        {proposal && !confirm.resolved && (
          <label className="ws-ledger-field">
            审批说明{noteRequired && "（必填）"}
            <textarea
              value={note}
              required={noteRequired}
              maxLength={1000}
              disabled={blocked}
              onChange={(event) => setNote(event.target.value)}
            />
          </label>
        )}
      </div>
      {confirm.resolved ? (
        <span className="ws-resolved-note" data-testid="action-confirm-resolved">
          {confirm.status ? resolutions[confirm.status] : "已执行"}
        </span>
      ) : (
        <div className="ws-ledger-actions">
          <button
            type="button"
            className="ws-btn-primary"
            data-testid={`action-confirm-btn-${confirm.kind}`}
            disabled={blocked || (noteRequired && !note.trim())}
            onClick={() => onConfirm(proposal
              ? { action: "approve", edited_fields: edits, decision_note: note.trim() || null }
              : undefined)}
          >
            {resolving ? "正在执行..." : confirm.confirm_label}
          </button>
          {proposal && (
            <>
              <button type="button" disabled={blocked} onClick={() => onConfirm({ action: "reject" })}>
                拒绝
              </button>
              <button type="button" disabled={blocked} onClick={() => onConfirm({ action: "cancel" })}>
                取消拟议动作
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}
