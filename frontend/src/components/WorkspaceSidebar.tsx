import { useEffect, useRef, useState } from "react";
import {
  Archive,
  ArchiveRestore,
  ChevronLeft,
  LogOut,
  MessageSquarePlus,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import type { StaffAccountProfile } from "../api/auth";
import type { ThreadListView, WorkThreadSummary } from "../api/workspace";
import { formatRoleTitle } from "../utils/format";

interface WorkspaceSidebarProps {
  staff: StaffAccountProfile;
  sidebarView: ThreadListView;
  pendingThreads: WorkThreadSummary[];
  recentThreads: WorkThreadSummary[];
  archivedThreads: WorkThreadSummary[];
  activeThreadId: string | null;
  searchQuery: string;
  sidebarOpenMobile: boolean;
  creatingChat: boolean;
  onSearchChange: (q: string) => void;
  onChangeView: (view: ThreadListView) => void;
  onSelectThread: (id: string) => void;
  onRenameThread: (item: WorkThreadSummary, newTitle: string) => void;
  onTogglePin: (item: WorkThreadSummary) => void;
  onRequestArchive: (item: WorkThreadSummary) => void;
  onRequestDelete: (item: WorkThreadSummary) => void;
  onStartNewChat: () => void;
  onCloseMobile: () => void;
  onLogout: () => void;
}

export function WorkspaceSidebar({
  staff,
  sidebarView,
  pendingThreads,
  recentThreads,
  archivedThreads,
  activeThreadId,
  searchQuery,
  sidebarOpenMobile,
  creatingChat,
  onSearchChange,
  onChangeView,
  onSelectThread,
  onRenameThread,
  onTogglePin,
  onRequestArchive,
  onRequestDelete,
  onStartNewChat,
  onCloseMobile,
  onLogout,
}: WorkspaceSidebarProps) {
  const avatarText = staff.display_name.trim().slice(0, 1) || "W";
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const sidebarRef = useRef<HTMLElement | null>(null);
  const renameInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!openMenuId) return;
    const handlePointerDown = (evt: MouseEvent) => {
      const target = evt.target as Node | null;
      if (target && sidebarRef.current && !sidebarRef.current.contains(target)) {
        setOpenMenuId(null);
        return;
      }
      if (
        target instanceof Element &&
        !target.closest(".ws-thread-menu") &&
        !target.closest(".ws-thread-menu-trigger")
      ) {
        setOpenMenuId(null);
      }
    };
    const handleKeyDown = (evt: KeyboardEvent) => {
      if (evt.key === "Escape") {
        setOpenMenuId(null);
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [openMenuId]);

  useEffect(() => {
    if (editingId && renameInputRef.current) {
      renameInputRef.current.focus();
      renameInputRef.current.select();
    }
  }, [editingId]);

  const commitRename = (item: WorkThreadSummary) => {
    const trimmed = editingTitle.trim();
    setEditingId(null);
    if (trimmed && trimmed !== item.title) {
      onRenameThread(item, trimmed);
    }
  };

  const pinnedThreads = [...pendingThreads, ...recentThreads]
    .filter((item) => item.is_pinned)
    .sort((a, b) => {
      const ta = a.pinned_at ? Date.parse(a.pinned_at) : 0;
      const tb = b.pinned_at ? Date.parse(b.pinned_at) : 0;
      return tb - ta;
    });
  const unpinnedPending = pendingThreads.filter((item) => !item.is_pinned);
  const unpinnedRecent = recentThreads.filter((item) => !item.is_pinned);

  const renderThreadRow = (item: WorkThreadSummary) => {
    const isMenuOpen = openMenuId === item.id;
    const isEditing = editingId === item.id;
    const isPinned = Boolean(item.is_pinned);
    const isArchived = Boolean(item.is_archived);

    return (
      <div
        key={item.id}
        className={`ws-thread-row-wrap ${isMenuOpen ? "is-menu-open" : ""}`}
      >
        {isEditing ? (
          <div className="ws-thread-row is-active ws-thread-row-editing">
            <span className={`ws-risk-dot tone-${item.risk_level}`} aria-hidden="true" />
            <input
              ref={renameInputRef}
              type="text"
              className="ws-thread-rename-input"
              data-testid={`thread-rename-input-${item.id}`}
              value={editingTitle}
              maxLength={256}
              aria-label="重命名会话"
              onChange={(e) => setEditingTitle(e.target.value)}
              onBlur={() => commitRename(item)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitRename(item);
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  setEditingId(null);
                }
              }}
            />
          </div>
        ) : (
          <button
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
              <span className="ws-thread-title-line">
                {isPinned && (
                  <Pin size={11} className="ws-pin-badge" aria-label="已置顶" />
                )}
                <span className="ws-thread-title">{item.title}</span>
              </span>
              <span className="ws-thread-sub">{item.subtitle}</span>
            </span>
          </button>
        )}

        {!isEditing && (
          <button
            type="button"
            className="ws-thread-menu-trigger"
            data-testid={`thread-menu-trigger-${item.id}`}
            aria-label={`更多操作：${item.title}`}
            aria-expanded={isMenuOpen}
            onClick={(e) => {
              e.stopPropagation();
              setOpenMenuId((curr) => (curr === item.id ? null : item.id));
            }}
          >
            <MoreHorizontal size={14} />
          </button>
        )}

        {isMenuOpen && (
          <div
            className="ws-thread-menu"
            role="menu"
            data-testid={`thread-menu-${item.id}`}
          >
            <button
              type="button"
              role="menuitem"
              className="ws-thread-menu-item"
              data-testid={`thread-action-rename-${item.id}`}
              onClick={(e) => {
                e.stopPropagation();
                setOpenMenuId(null);
                setEditingTitle(item.title);
                setEditingId(item.id);
              }}
            >
              <Pencil size={13} />
              <span>重命名</span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="ws-thread-menu-item"
              data-testid={`thread-action-pin-${item.id}`}
              onClick={(e) => {
                e.stopPropagation();
                setOpenMenuId(null);
                onTogglePin(item);
              }}
            >
              {isPinned ? <PinOff size={13} /> : <Pin size={13} />}
              <span>{isPinned ? "取消置顶" : "置顶"}</span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="ws-thread-menu-item"
              data-testid={`thread-action-archive-${item.id}`}
              onClick={(e) => {
                e.stopPropagation();
                setOpenMenuId(null);
                onRequestArchive(item);
              }}
            >
              {isArchived ? <ArchiveRestore size={13} /> : <Archive size={13} />}
              <span>{isArchived ? "取消归档" : "归档"}</span>
            </button>
            <button
              type="button"
              role="menuitem"
              className="ws-thread-menu-item is-danger"
              data-testid={`thread-action-delete-${item.id}`}
              onClick={(e) => {
                e.stopPropagation();
                setOpenMenuId(null);
                onRequestDelete(item);
              }}
            >
              <Trash2 size={13} />
              <span>删除</span>
            </button>
          </div>
        )}
      </div>
    );
  };

  return (
    <aside
      ref={sidebarRef}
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
            onChangeView("active");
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

        {sidebarView === "archived" ? (
          <button
            type="button"
            className="ws-view-toggle is-archived"
            data-testid="sidebar-view-active-btn"
            onClick={() => onChangeView("active")}
          >
            <ChevronLeft size={13} />
            <span>返回活跃会话</span>
          </button>
        ) : (
          <button
            type="button"
            className="ws-view-toggle"
            data-testid="sidebar-view-archived-btn"
            onClick={() => onChangeView("archived")}
          >
            <Archive size={13} />
            <span>已归档</span>
          </button>
        )}
      </div>

      <div className="ws-side-scroll scroll-y">
        {sidebarView === "archived" ? (
          <div className="ws-side-group">
            <div className="ws-side-heading" data-testid="archived-section-heading">
              已归档 ({archivedThreads.length})
            </div>
            {archivedThreads.length === 0 ? (
              <div className="ws-side-empty">暂无已归档的会话</div>
            ) : (
              archivedThreads.map(renderThreadRow)
            )}
          </div>
        ) : (
          <>
            {pinnedThreads.length > 0 && (
              <div className="ws-side-group">
                <div className="ws-side-heading" data-testid="pinned-section-heading">
                  已置顶 ({pinnedThreads.length})
                </div>
                {pinnedThreads.map(renderThreadRow)}
              </div>
            )}

            <div className="ws-side-group">
              <div className="ws-side-heading" data-testid="pending-section-heading">
                待你确认 ({unpinnedPending.length})
              </div>
              {unpinnedPending.length === 0 ? (
                <div className="ws-side-empty">当前没有待拍板的事项</div>
              ) : (
                unpinnedPending.map(renderThreadRow)
              )}
            </div>

            <div className="ws-side-group">
              <div className="ws-side-heading" data-testid="recent-section-heading">
                近期记录
              </div>
              {unpinnedRecent.length === 0 ? (
                <div className="ws-side-empty">暂无近期记录</div>
              ) : (
                unpinnedRecent.map(renderThreadRow)
              )}
            </div>
          </>
        )}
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
