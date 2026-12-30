import type { ActionProposalPayload } from "../api/workspace";
import {
  adjustmentTypeLabels,
  attendanceLabels,
  batchDecisionLabels,
  displayValue,
  fieldLabels,
  flagLabels,
  payoutPreview,
  proposalFlags,
  riskTierLabels,
  type ProposalEdits,
} from "./ledgerProposal";

interface Props {
  proposal: ActionProposalPayload;
  edits: ProposalEdits;
  disabled?: boolean;
  stepLabel?: string;
  onEdit?: (field: string, value: unknown) => void;
}

export function LedgerProposalFields({ proposal, edits, disabled, stepLabel, onEdit }: Props) {
  const flags = proposalFlags(proposal, edits);
  const preview = payoutPreview(proposal, edits);
  const facts = proposal.precondition_snapshot?.facts ?? {};
  const originalArgs = proposal.arguments ?? {};
  const editable = proposal.editable_fields ?? [];

  return (
    <fieldset
      className="ws-ledger-proposal"
      disabled={disabled}
      data-testid={`ledger-proposal-${proposal.tool_name}`}
    >
      <legend>{stepLabel ? `${stepLabel} · ${proposal.title}` : proposal.title}</legend>
      <span>{proposal.precondition_snapshot?.entity_id}</span>
      {flags.length > 0 && (
        <div className="ws-status-tag tone-high" role="status">
          高影响 · {flags.map((flag) => flagLabels[flag] ?? flag).join("、")}
        </div>
      )}
      {editable.map((field) => {
        const value = displayValue(Object.hasOwn(edits, field)
          ? edits[field] : Object.hasOwn(originalArgs, field) ? originalArgs[field] : facts[field]);
        const label = fieldLabels[field] ?? field;
        const before = facts[field];
        return (
          <label key={field} className="ws-ledger-field">
            <span>{label}</span>
            {Object.hasOwn(facts, field) && (
              <small>当前值 {attendanceLabels[String(before)] ?? (displayValue(before) || "空")}</small>
            )}
            {onEdit ? (
              field === "attendance_status" ? (
                <select value={value} onChange={(event) => onEdit(field, event.target.value)}>
                  {Object.entries(attendanceLabels).map(([key, text]) => (
                    <option key={key} value={key}>{text}</option>
                  ))}
                </select>
              ) : field === "adjustment_type" ? (
                <select value={value} onChange={(event) => onEdit(field, event.target.value)}>
                  {Object.entries(adjustmentTypeLabels).map(([key, text]) => (
                    <option key={key} value={key}>{text}</option>
                  ))}
                </select>
              ) : field === "decision" ? (
                <select value={value} onChange={(event) => onEdit(field, event.target.value)}>
                  {Object.entries(batchDecisionLabels).map(([key, text]) => (
                    <option key={key} value={key}>{text}</option>
                  ))}
                </select>
              ) : field === "risk_tier" ? (
                <select value={value} onChange={(event) => onEdit(field, event.target.value)}>
                  {Object.entries(riskTierLabels).map(([key, text]) => (
                    <option key={key} value={key}>{text}</option>
                  ))}
                </select>
              ) : (
                <input
                  value={value}
                  type={field.endsWith("_hours") || field === "delta_amount_cny" ? "number" : "text"}
                  step={field.endsWith("_hours") || field === "delta_amount_cny" ? "0.01" : undefined}
                  min={field.endsWith("_hours") ? 0 : undefined}
                  placeholder={field.startsWith("actual_clock_") ? "ISO 8601，含时区" : undefined}
                  onChange={(event) => onEdit(
                    field,
                    field.startsWith("actual_clock_") && !event.target.value
                      ? null : event.target.value,
                  )}
                />
              )
            ) : (
              <strong>
                {adjustmentTypeLabels[value] ??
                  batchDecisionLabels[value] ??
                  riskTierLabels[value] ??
                  attendanceLabels[value] ??
                  (value || "空")}
              </strong>
            )}
          </label>
        );
      })}
      {Object.entries(originalArgs)
        .filter(([field]) => !editable.includes(field) && field !== "shift_record_id")
        .map(([field, value]) => (
          <div className="ws-ledger-field" key={field}>
            <span>{fieldLabels[field] ?? field}</span>
            <strong>{displayValue(value)}</strong>
          </div>
        ))}
      {preview != null && <strong>建议结算差额 ¥{preview}</strong>}
    </fieldset>
  );
}
