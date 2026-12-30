import { ShieldCheck } from "lucide-react";
import { useState } from "react";
import { LedgerProposalFields } from "./LedgerProposalFields";
import { proposalFlags, type ActionEdits } from "./ledgerProposal";
import type { WorkspaceDraftView } from "../api/workspace";

interface InlineDraftCardProps {
  draft: WorkspaceDraftView;
  content: string;
  editedByHuman: boolean;
  confirming: boolean;
  onChangeContent: (content: string) => void;
  onConfirm: (actionEdits: ActionEdits, decisionNote: string) => void;
}

export function InlineDraftCard({
  draft,
  content,
  editedByHuman,
  confirming,
  onChangeContent,
  onConfirm,
}: InlineDraftCardProps) {
  const [actionEdits, setActionEdits] = useState<ActionEdits>({});
  const [note, setNote] = useState("");
  const proposals = draft.action_proposals ?? [];
  const noteRequired = proposals.some((proposal) =>
    proposalFlags(proposal, actionEdits[proposal.proposal_id] ?? {}).length > 0,
  );
  const canConfirm = !confirming && Boolean(content.trim()) && (!noteRequired || Boolean(note.trim()));

  return (
    <section className="ws-draft-card" data-testid="workspace-draft-card">
      <div className="ws-draft-top">
        <span>{draft.recipient_label}</span>
        <span className="ws-draft-hint" data-testid="draft-edit-indicator">
          {editedByHuman ? "已微调 · 可直接确认" : "点击文字即可直接微调"}
        </span>
      </div>

      {draft.diffs && draft.diffs.length > 0 && (
        <div className="ws-diff-list" data-testid="draft-diff-list">
          {draft.diffs.map((diff) => (
            <div key={`${diff.original}-${diff.rewritten}`} className="ws-diff-item">
              <div className="ws-diff-old">原句：{diff.original}</div>
              <div className="ws-diff-new">建议：{diff.rewritten}</div>
              {diff.reason && <div className="ws-diff-why">{diff.reason}</div>}
            </div>
          ))}
        </div>
      )}

      {draft.batch_metrics && draft.batch_metrics.length > 0 && (
        <div className="ws-fact-grid is-compact" data-testid="draft-batch-metrics">
          {draft.batch_metrics.map((metric) => (
            <div key={metric.label} className="ws-fact-cell">
              <span>{metric.label}</span>
              <strong className={metric.emphasis ? "is-emphasis" : ""}>{metric.value}</strong>
            </div>
          ))}
        </div>
      )}

      <textarea
        className="ws-inline-textarea"
        data-testid="draft-textarea"
        value={content}
        disabled={confirming}
        onChange={(e) => onChangeContent(e.target.value)}
        rows={6}
        aria-label={draft.recipient_label}
      />

      {proposals.map((proposal) => (
        <LedgerProposalFields
          key={proposal.proposal_id}
          proposal={proposal}
          disabled={confirming}
          edits={actionEdits[proposal.proposal_id] ?? {}}
          onEdit={(field, value) => setActionEdits((previous) => ({
            ...previous,
            [proposal.proposal_id]: { ...previous[proposal.proposal_id], [field]: value },
          }))}
        />
      ))}
      {proposals.length > 0 && (
        <label className="ws-ledger-field">
          审批说明{noteRequired && "（必填）"}
          <textarea
            value={note}
            maxLength={1000}
            required={noteRequired}
            disabled={confirming}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
      )}

      <div className="ws-draft-footer">
        <span className="ws-guardrail-note" data-testid="draft-guardrail-note">
          <ShieldCheck size={14} />
          <span>{draft.guardrail_note}</span>
        </span>
        <button
          type="button"
          className="ws-btn-primary"
          data-testid="draft-confirm-btn"
          disabled={!canConfirm}
          onClick={() => onConfirm(actionEdits, note.trim())}
        >
          {confirming ? "正在确认发出..." : draft.primary_action_label}
        </button>
      </div>
    </section>
  );
}
