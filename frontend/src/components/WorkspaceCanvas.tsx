import { useState, type FormEvent } from "react";
import {
  ArrowUp,
  Check,
  Copy,
  Info,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { CopilotDraftPayload } from "../api/copilot";
import {
  type WorkThreadDetail,
  type WorkspaceActionConfirm,
} from "../api/workspace";
import { ActionConfirmCard } from "./ActionConfirmCard";
import { CopilotEmptyState } from "./CopilotEmptyState";
import { EvidenceCollapse } from "./EvidenceCollapse";
import { InlineDraftCard } from "./InlineDraftCard";

interface WorkspaceCanvasProps {
  activeThread: WorkThreadDetail | null;
  loadingThread: boolean;
  confirmingDraft?: boolean;
  resolvingConfirmId?: string | null;
  pendingCount: number;
  evidenceExpanded: boolean;
  draftOverride: { content: string; editedByHuman: boolean } | null;
  copilotDraft?: CopilotDraftPayload | null;
  copilotDraftText?: string;
  thinkingText?: string | null;
  streamingReplyText?: string;
  sendingMessage?: boolean;
  onOpenMobileSidebar: () => void;
  onToggleEvidence: (threadId: string) => void;
  onUpdateDraftText: (threadId: string, content: string) => void;
  onUpdateCopilotDraftText?: (threadId: string, content: string) => void;
  onCopyCopilotDraft?: (content: string) => void;
  onConfirmPrimary: (threadId: string) => void;
  onResolveConfirmCard: (
    threadId: string,
    confirmId: string,
    kind: WorkspaceActionConfirm["kind"],
  ) => void;
  onSendMessage: (threadId: string, text: string) => void;
  onStartNewChat: () => void;
}

export function WorkspaceCanvas({
  activeThread,
  loadingThread,
  confirmingDraft = false,
  resolvingConfirmId = null,
  pendingCount,
  evidenceExpanded,
  draftOverride,
  copilotDraft,
  copilotDraftText,
  thinkingText,
  streamingReplyText = "",
  sendingMessage = false,
  onOpenMobileSidebar,
  onToggleEvidence,
  onUpdateDraftText,
  onUpdateCopilotDraftText,
  onCopyCopilotDraft,
  onConfirmPrimary,
  onResolveConfirmCard,
  onSendMessage,
  onStartNewChat,
}: WorkspaceCanvasProps) {
  const [composer, setComposer] = useState("");
  const [copiedDraft, setCopiedDraft] = useState(false);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!activeThread || activeThread.read_only_reason || sendingMessage || !composer.trim()) {
      return;
    }
    onSendMessage(activeThread.id, composer.trim());
    setComposer("");
  };

  const draftContent = draftOverride?.content ?? activeThread?.draft?.content ?? "";
  const draftEditedByHuman =
    draftOverride?.editedByHuman ?? activeThread?.draft?.edited_by_human ?? false;
  const messages = activeThread?.messages ?? [];
  const evidenceItems = activeThread?.evidence_items ?? [];
  const evidenceSummary = activeThread?.evidence_summary ?? "";

  return (
    <main className="ws-main" data-testid="workspace-canvas">
      <div className="ws-mobile-bar">
        <button
          type="button"
          className="ws-ghost-pill"
          data-testid="mobile-sidebar-toggle"
          onClick={onOpenMobileSidebar}
        >
          工作会话列表 ({pendingCount})
        </button>
        <span className="ws-mobile-title">{activeThread?.title ?? "Wings"}</span>
      </div>

      {loadingThread && !activeThread ? (
        <div className="ws-stream scroll-y">
          <div className="ws-column">
            <div className="ws-empty-copilot">
              <div className="ws-empty-mark">
                <Sparkles size={20} />
              </div>
              <p>正在加载工作会话内容...</p>
            </div>
          </div>
        </div>
      ) : !activeThread ? (
        <div className="ws-stream scroll-y">
          <div className="ws-column">
            <div className="ws-empty-copilot" data-testid="workspace-empty-state">
              <div className="ws-empty-mark">
                <Sparkles size={20} />
              </div>
              <h1>今天想核查什么，或发来一段文案让我把关？</h1>
              <p>
                你可以从左侧选择待确认事项处理，或发起新对话查询任意零工班次、结算与合规规则。
              </p>
              <button
                type="button"
                className="ws-btn-primary"
                onClick={onStartNewChat}
              >
                发起新对话
              </button>
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="ws-stream scroll-y">
            <div className="ws-column">
              {activeThread.category === "Copilot" &&
              messages.length === 0 &&
              !thinkingText &&
              !streamingReplyText ? (
                <CopilotEmptyState
                  onSelectStarter={(starter) => onSendMessage(activeThread.id, starter)}
                  disabled={sendingMessage}
                />
              ) : (
                <>
                  <header className="ws-thread-head">
                    <div className="ws-thread-meta">
                      <span className={`ws-status-tag tone-${activeThread.risk_level}`}>
                        {activeThread.risk_label}
                      </span>
                      <span>{activeThread.updated_at_label}</span>
                    </div>
                    <h1 data-testid="thread-detail-title">{activeThread.title}</h1>
                  </header>

                  {activeThread.read_only_reason && (
                    <div className="ws-readonly-banner" data-testid="thread-readonly-banner">
                      <Info size={15} />
                      <span>{activeThread.read_only_reason}</span>
                    </div>
                  )}

                  <div className="ws-msg-list">
                    {messages.map((msg) => (
                      <div key={msg.id} className={`ws-msg is-${msg.sender}`}>
                        {msg.sender === "system" ? (
                          <div className="ws-sys-notice">
                            <Check size={14} />
                            <span>{msg.text}</span>
                          </div>
                        ) : (
                          <>
                            <div className="ws-msg-author">
                              <span>{msg.sender_name}</span>
                              <small>{msg.timestamp}</small>
                            </div>
                            <div className="ws-msg-body">{msg.text}</div>

                            {msg.fact_summary_card && (
                              <div className="ws-fact-card">
                                <div className="ws-fact-title">
                                  {msg.fact_summary_card.title}
                                </div>
                                <div className="ws-fact-grid">
                                  {(msg.fact_summary_card.items ?? []).map((pair) => (
                                    <div key={pair.label} className="ws-fact-cell">
                                      <span>{pair.label}</span>
                                      <strong className={pair.emphasis ? "is-emphasis" : ""}>
                                        {pair.value}
                                      </strong>
                                    </div>
                                  ))}
                                </div>
                              </div>
                            )}

                            {msg.action_confirm && (
                              <ActionConfirmCard
                                confirm={msg.action_confirm}
                                resolving={resolvingConfirmId === msg.action_confirm.id}
                                disabled={
                                  Boolean(activeThread.read_only_reason) ||
                                  (resolvingConfirmId !== null &&
                                    resolvingConfirmId !== msg.action_confirm.id)
                                }
                                onConfirm={() =>
                                  onResolveConfirmCard(
                                    activeThread.id,
                                    msg.action_confirm!.id,
                                    msg.action_confirm!.kind,
                                  )
                                }
                              />
                            )}
                          </>
                        )}
                      </div>
                    ))}

                    {streamingReplyText && (
                      <div className="ws-msg is-ai" data-testid="streaming-ai-message">
                        <div className="ws-msg-author">
                          <span>Wings 助手</span>
                          <small>正在回复</small>
                        </div>
                        <div className="ws-msg-body">
                          {streamingReplyText}
                          <span className="ws-stream-cursor" aria-hidden="true" />
                        </div>
                      </div>
                    )}

                    {thinkingText && (
                      <div className="ws-thinking-line" data-testid="workspace-thinking-line">
                        <span className="ws-thinking-dot" aria-hidden="true" />
                        <span>{thinkingText}</span>
                      </div>
                    )}
                  </div>

                  <EvidenceCollapse
                    summary={evidenceSummary}
                    items={evidenceItems}
                    expanded={evidenceExpanded}
                    onToggle={() => onToggleEvidence(activeThread.id)}
                  />

                  {activeThread.draft && !activeThread.read_only_reason && (
                    <InlineDraftCard
                      draft={activeThread.draft}
                      content={draftContent}
                      editedByHuman={draftEditedByHuman}
                      confirming={confirmingDraft}
                      onChangeContent={(nextText) =>
                        onUpdateDraftText(activeThread.id, nextText)
                      }
                      onConfirm={() => onConfirmPrimary(activeThread.id)}
                    />
                  )}

                  {activeThread.category === "Copilot" &&
                    copilotDraft &&
                    !activeThread.read_only_reason && (
                      <section className="ws-draft-card" data-testid="copilot-draft-card">
                        <div className="ws-draft-top">
                          <span>{copilotDraft.title}</span>
                          <span className={`ws-status-tag tone-${copilotDraft.risk_level}`}>
                            {copilotDraft.verdict_label}
                          </span>
                        </div>

                        {(copilotDraft.diffs ?? []).length > 0 && (
                          <div className="ws-diff-list">
                            {(copilotDraft.diffs ?? []).map((diff) => (
                              <div key={diff.original} className="ws-diff-item">
                                <div className="ws-diff-old">原句：{diff.original}</div>
                                <div className="ws-diff-new">建议：{diff.rewritten}</div>
                                {diff.reason && <div className="ws-diff-why">{diff.reason}</div>}
                              </div>
                            ))}
                          </div>
                        )}

                        <textarea
                          className="ws-inline-textarea"
                          data-testid="copilot-draft-textarea"
                          value={copilotDraftText ?? copilotDraft.rewritten_text}
                          onChange={(e) =>
                            onUpdateCopilotDraftText?.(activeThread.id, e.target.value)
                          }
                          rows={5}
                          aria-label={copilotDraft.title}
                        />

                        <div className="ws-draft-footer">
                          <span className="ws-guardrail-note">
                            <ShieldCheck size={14} />
                            <span>{copilotDraft.guardrail_note}</span>
                          </span>
                          <button
                            type="button"
                            className="ws-btn-primary"
                            data-testid="copy-copilot-draft-btn"
                            onClick={() => {
                              const textToCopy =
                                copilotDraftText ?? copilotDraft.rewritten_text;
                              onCopyCopilotDraft?.(textToCopy);
                              setCopiedDraft(true);
                              window.setTimeout(() => setCopiedDraft(false), 1800);
                            }}
                          >
                            {copiedDraft ? (
                              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                                <Check size={14} />
                                已复制合规文案
                              </span>
                            ) : (
                              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                                <Copy size={14} />
                                复制合规文案
                              </span>
                            )}
                          </button>
                        </div>
                      </section>
                    )}

                  {!activeThread.draft &&
                    ((activeThread.sent_messages && activeThread.sent_messages.length > 0) ||
                      activeThread.sent_summary) && (
                      <section className="ws-sent-card" data-testid="sent-summary-card">
                        <div className="ws-sent-head">正式对外内容（已存证留痕）</div>
                        {(activeThread.sent_messages && activeThread.sent_messages.length > 0
                          ? activeThread.sent_messages
                          : [activeThread.sent_summary!]
                        ).map((sentItem, idx) => (
                          <p
                            key={`${idx}-${sentItem.slice(0, 24)}`}
                            className={idx > 0 ? "ws-sent-amendment" : undefined}
                          >
                            {idx > 0 ? `追加更正 #${idx}：${sentItem}` : sentItem}
                          </p>
                        ))}
                      </section>
                    )}
                </>
              )}
            </div>
          </div>

          <div className="ws-composer-wrap">
            <form className="ws-composer-pill" onSubmit={handleSubmit}>
              <input
                type="text"
                data-testid="workspace-composer-input"
                value={composer}
                disabled={Boolean(activeThread.read_only_reason) || sendingMessage}
                onChange={(e) => setComposer(e.target.value)}
                placeholder={
                  activeThread.read_only_reason
                    ? "当前工作会话为只读状态，不可发起操作指令"
                    : activeThread.draft
                      ? "告诉 AI 怎么改（如“语气柔和点，加上明晚补发”），或继续追问历史记录…"
                      : "直接输入问题、粘贴招聘文案，或让 AI 追加更正说明…"
                }
              />
              <button
                type="submit"
                className="ws-send-circle"
                data-testid="workspace-composer-send"
                disabled={
                  Boolean(activeThread.read_only_reason) || sendingMessage || !composer.trim()
                }
                aria-label="发送指令"
              >
                <ArrowUp size={16} />
              </button>
            </form>
          </div>
        </>
      )}
    </main>
  );
}
