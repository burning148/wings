import { ChevronRight, Sparkles } from "lucide-react";
import { COPILOT_STARTERS } from "../api/workspace";

interface CopilotEmptyStateProps {
  onSelectStarter: (starter: string) => void;
  disabled?: boolean;
}

export function CopilotEmptyState({
  onSelectStarter,
  disabled = false,
}: CopilotEmptyStateProps) {
  return (
    <div className="ws-empty-copilot" data-testid="copilot-empty-state">
      <div className="ws-empty-mark">
        <Sparkles size={20} />
      </div>
      <h1>今天想核查什么，或发来一段文案让我把关？</h1>
      <p>
        你可以直接查询任意零工的班次与结算事实，粘贴用工企业招聘文案做合规体检，或查看今天的高危待办态势。
      </p>
      <div className="ws-starter-list">
        {COPILOT_STARTERS.map((starter, idx) => (
          <button
            key={starter}
            type="button"
            className="ws-starter-item"
            data-testid={`copilot-starter-${idx}`}
            disabled={disabled}
            onClick={() => onSelectStarter(starter)}
          >
            <span>{starter}</span>
            <ChevronRight size={14} />
          </button>
        ))}
      </div>
    </div>
  );
}
