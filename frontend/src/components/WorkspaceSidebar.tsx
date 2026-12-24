import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Archive,
  ArchiveRestore,
  ChevronLeft,
  Loader2,
  LogOut,
  MessageSquarePlus,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Pin,
  PinOff,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import { hasAdminPermission, type StaffAccountProfile } from "../api/auth";
import type { ThreadListView, WorkThreadSummary } from "../api/workspace";
import { formatRoleTitle } from "../utils/format";
import { groupThreadsByTime } from "../utils/threadGroups";
import { ThemeToggleButton } from "./ThemeToggleButton";

interface WorkspaceSidebarProps {
  staff: StaffAccountProfile;
  sidebarView: ThreadListView;
  pendingThreads: WorkThreadSummary[];
  pinnedThreads: WorkThreadSummary[];
  recentThreads: WorkThreadSummary[];
  archivedThreads: WorkThreadSummary[];
  hasMore: boolean;
  loadingMore: boolean;
  activeThreadId: string | null;
  runningThreadIds?: ReadonlySet<string>;
  stoppingThreadIds?: ReadonlySet<string>;
  searchQuery: string;
  sidebarOpenMobile: boolean;
  sidebarCollapsedDesktop: boolean;
  creatingChat: boolean;
  onSearchChange: (q: string) => void;
  onOpenSearchModal: () => void;
  onChangeView: (view: ThreadListView) => void;
  onLoadMore: () => void;
  onToggleCollapseDesktop: () => void;
  onSelectThread: (id: string) => void;
  onRenameThread: (item: WorkThreadSummary, newTitle: string) => void;
  onTogglePin: (item: WorkThreadSummary) => void;
  onRequestArchive: (item: WorkThreadSummary) => void;
  onRequestDelete: (item: WorkThreadSummary) => void;
  onStartNewChat: () => void;
  onCloseMobile: () => void;
  onOpenAdmin?: () => void;
  onLogout: () => void;
}

export function WorkspaceSidebar({
  staff,
  sidebarView,
  pendingThreads,
  pinnedThreads,
  recentThreads,
  archivedThreads,
  hasMore,
  loadingMore,
  activeThreadId,
  runningThreadIds,
  stoppingThreadIds,
  searchQuery,
  sidebarOpenMobile,
  sidebarCollapsedDesktop,
  creatingChat,
  onSearchChange,
  onOpenSearchModal,
  onChangeView,
  onLoadMore,
  onToggleCollapseDesktop,
  onSelectThread,
  onRenameThread,
  onTogglePin,
  onRequestArchive,
  onRequestDelete,
  onStartNewChat,
  onCloseMobile,
  onOpenAdmin,
  onLogout,
}: WorkspaceSidebarProps) {
  const canOpenAdmin = hasAdminPermission(staff);
  const avatarText = staff.display_name.trim().slice(0, 1) || "W";
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const sidebarRef = useRef<HTMLElement | null>(null);
  const renameInputRef = useRef<HTMLInputElement | null>(null);

  const isMac =
    typeof navigator !== "undefined" &&
    /mac|iphone|ipad/i.test(navigator.platform || navigator.userAgent);
  const shortcutLabel = isMac ? "⌘K" : "Ctrl K";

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

  // 合并置顶列表（兼容服务端 pinned 字段与本地置顶状态），并确保待办/常规列表不重复渲染已置顶项
  const resolvedPinned = useMemo(() => {
    const map = new Map<string, WorkThreadSummary>();
    for (const item of [...pinnedThreads, ...pendingThreads, ...recentThreads]) {
      if (item.is_pinned) {
        map.set(item.id, item);
      }
    }
    return Array.from(map.values()).sort((a, b) => {
      const ta = a.pinned_at ? Date.parse(a.pinned_at) : 0;
      const tb = b.pinned_at ? Date.parse(b.pinned_at) : 0;
      if (tb !== ta) return tb - ta;
      return Date.parse(b.updated_at) - Date.parse(a.updated_at);
    });
  }, [pinnedThreads, pendingThreads, recentThreads]);

  const pinnedIdSet = useMemo(
    () => new Set(resolvedPinned.map((item) => item.id)),
    [resolvedPinned],
  );
  const unpinnedPending = useMemo(
    () => pendingThreads.filter((item) => !item.is_pinned && !pinnedIdSet.has(item.id)),
    [pendingThreads, pinnedIdSet],
  );
  const unpinnedRecent = useMemo(
    () => recentThreads.filter((item) => !item.is_pinned && !pinnedIdSet.has(item.id)),
    [recentThreads, pinnedIdSet],
  );
  const recentTimeGroups = useMemo(
    () => groupThreadsByTime(unpinnedRecent),
    [unpinnedRecent],
  );

  const handleScroll = (event: React.UIEvent<HTMLDivElement>) => {
    if (!hasMore || loadingMore) return;
    const el = event.currentTarget;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 80) {
      onLoadMore();
    }
  };

  const renderThreadRow = (item: WorkThreadSummary) => {
    const isMenuOpen = openMenuId === item.id;
    const isEditing = editingId === item.id;
    const isPinned = Boolean(item.is_pinned);
    const isArchived = Boolean(item.is_archived);
    const isStopping =
      item.run_status === "stopping" || Boolean(stoppingThreadIds?.has(item.id));
    const isRunning =
      isStopping || Boolean(item.is_running || runningThreadIds?.has(item.id));
    const subtitleText =
      searchQuery.trim() && item.match_snippet ? item.match_snippet : item.subtitle;

    return (
      <div
        key={item.id}
        className={`ws-thread-row-wrap ${activeThreadId === item.id ? "is-active" : ""} ${isMenuOpen ? "is-menu-open" : ""}`}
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
                {isRunning && (
                  <>
                    {isStopping && (
                      <span
                        className="ws-thread-stopping-label"
                        data-testid={`thread-stopping-indicator-${item.id}`}
                      >
                        正在停止…
                      </span>
                    )}
                    <span
                      className={`ws-thread-running-indicator ${isStopping ? "is-stopping" : ""}`}
                      data-testid={`thread-running-indicator-${item.id}`}
                      aria-label={isStopping ? "正在停止…" : "正在后台运行"}
                      title={isStopping ? "正在停止…" : "正在后台运行"}
                    />
                  </>
                )}
              </span>
              <span className="ws-thread-sub">{subtitleText}</span>
              {item.uncovered_scope_warning && (
                <span
                  className="ws-uncovered-badge"
                  data-testid={`uncovered-scope-badge-${item.id}`}
                  title={item.uncovered_scope_message ?? "未覆盖企业/站点兜底预警"}
                >
                  <AlertTriangle size={11} aria-hidden="true" />
                  <span>未覆盖预警</span>
                </span>
              )}
            </span>
          </button>
        )}

        {!isEditing && (
          <button
            type="button"
            className="ws-thread-menu-trigger"
            data-testid={`thread-menu-trigger-${item.id}`}
            aria-label={`更多操作：${item.title}`}
            title="更多操作"
            aria-expanded={isMenuOpen}
            onClick={(e) => {
              e.stopPropagation();
              setOpenMenuId((curr) => (curr === item.id ? null : item.id));
            }}
          >
            <MoreHorizontal size={16} strokeWidth={2.2} />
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

  const sidebarClasses = [
    "ws-sidebar",
    sidebarOpenMobile ? "is-open" : "",
    sidebarCollapsedDesktop ? "is-collapsed" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <aside
      ref={sidebarRef}
      className={sidebarClasses}
      data-testid="workspace-sidebar"
      data-collapsed={sidebarCollapsedDesktop ? "true" : "false"}
    >
      {sidebarCollapsedDesktop && !sidebarOpenMobile ? (
        <div className="ws-side-rail">
          <div className="ws-side-rail-top">
            <button
              type="button"
              className="ws-icon-btn ws-rail-btn"
              data-testid="sidebar-toggle-btn"
              onClick={onToggleCollapseDesktop}
              title="展开侧栏"
              aria-label="展开侧栏"
              aria-expanded={false}
            >
              <PanelLeftOpen size={16} />
            </button>
            <button
              type="button"
              className="ws-icon-btn ws-rail-btn"
              data-testid="new-chat-btn"
              disabled={creatingChat}
              onClick={() => {
                onChangeView("active");
                onStartNewChat();
              }}
              title="新对话"
              aria-label="新对话"
            >
              <MessageSquarePlus size={16} />
            </button>
            <button
              type="button"
              className="ws-icon-btn ws-rail-btn"
              data-testid="sidebar-search-modal-btn"
              onClick={onOpenSearchModal}
              title={`快捷搜索 (${shortcutLabel})`}
              aria-label="快捷搜索"
            >
              <Search size={16} />
            </button>
          </div>
          <div className="ws-side-rail-bottom">
            {canOpenAdmin && onOpenAdmin && (
              <button
                type="button"
                className="ws-icon-btn ws-rail-btn"
                data-testid="open-admin-btn"
                onClick={onOpenAdmin}
                title="权限与组织管理"
                aria-label="权限与组织管理"
              >
                <ShieldCheck size={16} />
              </button>
            )}
            <ThemeToggleButton className="ws-icon-btn ws-rail-btn" iconSize={16} />
            <span className="ws-avatar" title={`${staff.display_name}（${formatRoleTitle(staff.role)}）`}>
              {avatarText}
            </span>
          </div>
        </div>
      ) : (
        <>
          <div className="ws-side-top">
            <div className="ws-brand-row">
              <div className="ws-brand-left">
                <span className="ws-brand-mark" aria-hidden="true">
                  <Sparkles size={14} />
                </span>
                <span className="ws-brand-name">Wings</span>
              </div>
              <button
                type="button"
                className="ws-icon-btn ws-sidebar-collapse-btn"
                data-testid="sidebar-toggle-btn"
                onClick={onToggleCollapseDesktop}
                title="收起侧栏"
                aria-label="收起侧栏"
                aria-expanded={true}
              >
                <PanelLeftClose size={15} />
              </button>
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

            <div className="ws-search-box">
              <Search size={14} aria-hidden="true" />
              <input
                type="text"
                data-testid="thread-search-input"
                value={searchQuery}
                onChange={(e) => onSearchChange(e.target.value)}
                placeholder="搜索标题或消息正文"
                aria-label="搜索零工、企业、事项或消息正文"
              />
              <button
                type="button"
                className="ws-search-kbd-btn"
                data-testid="sidebar-search-modal-btn"
                onClick={onOpenSearchModal}
                title={`打开快捷搜索 (${shortcutLabel})`}
                aria-label={`打开快捷搜索 (${shortcutLabel})`}
              >
                <kbd>{shortcutLabel}</kbd>
              </button>
            </div>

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

          <div
            className="ws-side-scroll scroll-y"
            data-testid="sidebar-thread-scroll"
            onScroll={handleScroll}
          >
            {sidebarView === "archived" ? (
              <section className="ws-side-group">
                <div className="ws-side-heading" data-testid="archived-section-heading">
                  已归档 ({archivedThreads.length})
                </div>
                {archivedThreads.length === 0 ? (
                  <div className="ws-side-empty">暂无已归档的会话</div>
                ) : (
                  archivedThreads.map(renderThreadRow)
                )}
              </section>
            ) : (
              <>
                {unpinnedPending.length > 0 && (
                  <section className="ws-side-group">
                    <div className="ws-side-heading" data-testid="pending-section-heading">
                      待你确认 ({unpinnedPending.length})
                    </div>
                    {unpinnedPending.map(renderThreadRow)}
                  </section>
                )}

                {resolvedPinned.length > 0 && (
                  <section className="ws-side-group">
                    <div className="ws-side-heading" data-testid="pinned-section-heading">
                      已置顶 ({resolvedPinned.length})
                    </div>
                    {resolvedPinned.map(renderThreadRow)}
                  </section>
                )}

                <section className="ws-side-group">
                  <div className="ws-side-heading" data-testid="recent-section-heading">
                    近期记录
                  </div>
                  {recentTimeGroups.length === 0 ? (
                    <div className="ws-side-empty">
                      {searchQuery.trim() ? "未找到匹配的会话" : "暂无近期记录"}
                    </div>
                  ) : (
                    recentTimeGroups.map((group) => (
                      <div
                        key={group.label}
                        className="ws-side-subgroup"
                        data-testid={`time-group-${group.label}`}
                      >
                        <div className="ws-side-subheading">{group.label}</div>
                        {group.items.map(renderThreadRow)}
                      </div>
                    ))
                  )}
                </section>
              </>
            )}

            {loadingMore && (
              <div className="ws-side-loading-more" data-testid="sidebar-loading-more">
                <Loader2 size={13} className="ws-spin" aria-hidden="true" />
                <span>正在加载更多会话…</span>
              </div>
            )}
          </div>

          <div className="ws-side-footer" data-testid="staff-footer">
            {canOpenAdmin && onOpenAdmin && (
              <button
                type="button"
                className="ws-admin-entry-btn"
                data-testid="open-admin-btn"
                onClick={onOpenAdmin}
              >
                <ShieldCheck size={14} aria-hidden="true" />
                <span>权限与组织管理</span>
              </button>
            )}
            <div className="ws-side-footer-row">
              <div className="ws-staff-chip">
                <span className="ws-avatar">{avatarText}</span>
                <span className="ws-staff-meta">
                  <strong data-testid="staff-display-name">{staff.display_name}</strong>
                  <small data-testid="staff-role-title">{formatRoleTitle(staff.role)}</small>
                </span>
              </div>
              <div className="ws-side-footer-actions">
                <ThemeToggleButton className="ws-icon-btn" iconSize={15} />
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
            </div>
          </div>
        </>
      )}
    </aside>
  );
}
