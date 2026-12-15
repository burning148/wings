import { LogOut, MessageSquarePlus, Search, Sparkles } from "lucide-react";
import type { StaffAccountProfile } from "../api/auth";
import type { WorkThreadSummary } from "../api/workspace";
import { formatRoleTitle } from "../utils/format";

interface WorkspaceSidebarProps {
  staff: StaffAccountProfile;
  pendingThreads: WorkThreadSummary[];
  recentThreads: WorkThreadSummary[];
  activeThreadId: string | null;
  searchQuery: string;
  sidebarOpenMobile: boolean;
  creatingChat: boolean;
  onSearchChange: (q: string) => void;
  onSelectThread: (id: string) => void;
  onStartNewChat: () => void;
  onCloseMobile: () => void;
  onLogout: () => void;
}

export function WorkspaceSidebar({
  staff,
  pendingThreads,
  recentThreads,
  activeThreadId,
  searchQuery,
  sidebarOpenMobile,
  creatingChat,
  onSearchChange,
  onSelectThread,
  onStartNewChat,
  onCloseMobile,
  onLogout,
}: WorkspaceSidebarProps) {
  const avatarText = staff.display_name.trim().slice(0, 1) || "W";

  return (
    <aside
      className={`ws-sidebar ${sidebarOpenMobile ? "is-open" : ""}`}
      data-testid="workspace-sidebar"
    >
      <div className="ws-side-top">
        <div className="ws-brand-row">
          <span className="ws-brand-mark" aria-hidden="true">
            <Sparkles size={14} />
          </span>
          <span className="ws-brand-name">Wings</span>
        </div>

        <button
          type="button"
          className="ws-btn-new-chat"
          data-testid="new-chat-btn"
          disabled={creatingChat}
          onClick={() => {
            onStartNewChat();
            onCloseMobile();
          }}
        >
          <MessageSquarePlus size={15} />
          <span>{creatingChat ? "正在创建..." : "新对话"}</span>
        </button>

        <label className="ws-search-box">
          <Search size={14} />
          <input
            type="text"
            data-testid="thread-search-input"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="搜索零工、企业或事项"
            aria-label="搜索零工、企业或事项"
          />
        </label>
      </div>

      <div className="ws-side-scroll scroll-y">
        <div className="ws-side-group">
          <div className="ws-side-heading" data-testid="pending-section-heading">
            待你确认 ({pendingThreads.length})
          </div>
          {pendingThreads.length === 0 ? (
            <div className="ws-side-empty">当前没有待拍板的事项</div>
          ) : (
            pendingThreads.map((item) => (
              <button
                key={item.id}
                type="button"
                data-testid={`thread-row-${item.id}`}
                className={`ws-thread-row ${activeThreadId === item.id ? "is-active" : ""}`}
                onClick={() => {
                  onSelectThread(item.id);
                  onCloseMobile();
                }}
              >
                <span className={`ws-risk-dot tone-${item.risk_level}`} aria-hidden="true" />
                <span className="ws-thread-copy">
                  <span className="ws-thread-title">{item.title}</span>
                  <span className="ws-thread-sub">{item.subtitle}</span>
                </span>
              </button>
            ))
          )}
        </div>

        <div className="ws-side-group">
          <div className="ws-side-heading" data-testid="recent-section-heading">
            近期记录
          </div>
          {recentThreads.length === 0 ? (
            <div className="ws-side-empty">暂无近期记录</div>
          ) : (
            recentThreads.map((item) => (
              <button
                key={item.id}
                type="button"
                data-testid={`thread-row-${item.id}`}
                className={`ws-thread-row ${activeThreadId === item.id ? "is-active" : ""}`}
                onClick={() => {
                  onSelectThread(item.id);
                  onCloseMobile();
                }}
              >
                <span className={`ws-risk-dot tone-${item.risk_level}`} aria-hidden="true" />
                <span className="ws-thread-copy">
                  <span className="ws-thread-title">{item.title}</span>
                  <span className="ws-thread-sub">{item.subtitle}</span>
                </span>
              </button>
            ))
          )}
        </div>
      </div>

      <div className="ws-side-footer" data-testid="staff-footer">
        <div className="ws-staff-chip">
          <span className="ws-avatar">{avatarText}</span>
          <span className="ws-staff-meta">
            <strong data-testid="staff-display-name">{staff.display_name}</strong>
            <small data-testid="staff-role-title">{formatRoleTitle(staff.role)}</small>
          </span>
        </div>
        <button
          type="button"
          className="ws-icon-btn"
          data-testid="logout-btn"
          onClick={onLogout}
          title="退出登录"
          aria-label="退出登录"
        >
          <LogOut size={15} />
        </button>
      </div>
    </aside>
  );
}
