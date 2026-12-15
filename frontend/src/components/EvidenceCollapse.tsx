import { ChevronDown, ChevronRight } from "lucide-react";
import type { WorkspaceEvidenceItem } from "../api/workspace";

interface EvidenceCollapseProps {
  summary: string;
  items: WorkspaceEvidenceItem[];
  expanded: boolean;
  onToggle: () => void;
}

export function EvidenceCollapse({
  summary,
  items,
  expanded,
  onToggle,
}: EvidenceCollapseProps) {
  if (items.length === 0) {
    return null;
  }

  const label = summary.trim() || `已核对 ${items.length} 条业务与合规依据`;

  return (
    <div className="ws-evidence-collapse">
      <button
        type="button"
        className="ws-evidence-trigger"
        data-testid="evidence-toggle-btn"
        aria-expanded={expanded}
        onClick={onToggle}
      >
        <span>{label}</span>
        {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
      </button>

      {expanded && (
        <div className="ws-evidence-drawer" data-testid="evidence-drawer">
          {items.map((ev) => (
            <div key={ev.id} className="ws-evidence-item">
              <span className="ws-evidence-kicker">{ev.label}</span>
              <strong>{ev.title}</strong>
              <p>{ev.detail}</p>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
