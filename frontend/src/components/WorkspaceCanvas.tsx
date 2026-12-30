import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  Copy,
  Info,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Square,
} from "lucide-react";
import type { CopilotDraftPayload } from "../api/copilot";
import type { AgentTraceStep } from "../api/sse";
import {
  type WorkThreadDetail,
  type WorkThreadMessageView,
  type ResolveThreadActionRequest,
  type WorkspaceActionConfirm,
} from "../api/workspace";
import { getTraceFinishReasonMeta } from "../utils/traceFinishReason";
import { ActionConfirmCard } from "./ActionConfirmCard";
import type { ActionEdits } from "./ledgerProposal";
import { AgentProcessTrace } from "./AgentProcessTrace";
import { CopilotEmptyState } from "./CopilotEmptyState";
import { EvidenceCollapse } from "./EvidenceCollapse";
import { InlineDraftCard } from "./InlineDraftCard";
import { MarkdownMessage } from "./MarkdownMessage";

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
  streamingReplyText?: string;
  activeTraceSteps?: AgentTraceStep[];
  traceElapsedSeconds?: number;
  hasDeltaStarted?: boolean;
  completedTracesByMsgId?: Record<string, { steps: AgentTraceStep[]; elapsedSeconds: number }>;
  sendingMessage?: boolean;
  isStopping?: boolean;
  pendingDraftMessage?: WorkThreadMessageView | null;
  runDisconnected?: boolean;
  onReconnectRun?: () => void;
  onStopStreaming?: () => void;
  onOpenMobileSidebar: () => void;
  onToggleEvidence: (threadId: string) => void;
  onUpdateDraftText: (threadId: string, content: string) => void;
  onUpdateCopilotDraftText?: (threadId: string, content: string) => void;
  onCopyCopilotDraft?: (content: string) => void;
  onConfirmPrimary: (threadId: string, actionEdits: ActionEdits, note: string) => void;
  onResolveConfirmCard: (
    threadId: string,
    confirm: WorkspaceActionConfirm,
    payload?: ResolveThreadActionRequest,
  ) => void;
  onSendMessage: (threadId: string | null, text: string) => void;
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
  streamingReplyText = "",
  activeTraceSteps = [],
  traceElapsedSeconds = 0,
  hasDeltaStarted = false,
  completedTracesByMsgId = {},
  sendingMessage = false,
  isStopping = false,
  pendingDraftMessage = null,
  runDisconnected = false,
  onReconnectRun,
  onStopStreaming,
  onOpenMobileSidebar,
  onToggleEvidence,
  onUpdateDraftText,
  onUpdateCopilotDraftText,
  onCopyCopilotDraft,
  onConfirmPrimary,
  onResolveConfirmCard,
  onSendMessage,
}: WorkspaceCanvasProps) {
  const [composer, setComposer] = useState("");
  const [copiedDraft, setCopiedDraft] = useState(false);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);

  const streamRef = useRef<HTMLDivElement | null>(null);
  const formRef = useRef<HTMLFormElement | null>(null);
  const isAtBottomRef = useRef(true);

  const draftContent = draftOverride?.content ?? activeThread?.draft?.content ?? "";
  const draftEditedByHuman =
    draftOverride?.editedByHuman ?? activeThread?.draft?.edited_by_human ?? false;
  const messages = activeThread?.messages ?? [];
  const evidenceItems = activeThread?.evidence_items ?? [];
  const evidenceSummary = activeThread?.evidence_summary ?? "";

  useEffect(() => {
    isAtBottomRef.current = true;
    setShowScrollBottom(false);
    const el = streamRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [activeThread?.id]);

  useEffect(() => {
    const el = streamRef.current;
    if (!el || !isAtBottomRef.current) {
      return;
    }
    el.scrollTop = el.scrollHeight;
  }, [messages.length, streamingReplyText, activeTraceSteps.length]);

  const handleStreamScroll = () => {
    const el = streamRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    isAtBottomRef.current = atBottom;
    setShowScrollBottom(!atBottom);
  };

  const scrollToBottom = (behavior: ScrollBehavior = "smooth") => {
    const el = streamRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior });
    isAtBottomRef.current = true;
    setShowScrollBottom(false);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (activeThread?.read_only_reason || sendingMessage || !composer.trim()) {
      return;
    }
    isAtBottomRef.current = true;
    setShowScrollBottom(false);
    onSendMessage(activeThread ? activeThread.id : null, composer.trim());
    setComposer("");
  };

  const isBlankCopilotView =
    (!activeThread || (activeThread.category === "Copilot" && messages.length === 0)) &&
    !pendingDraftMessage &&
    activeTraceSteps.length === 0 &&
    !streamingReplyText;
  const effectiveStopping = Boolean(isStopping || activeThread?.run_status === "stopping");
  const isReadOnly = Boolean(activeThread?.read_only_reason);

  const handleCopyMessage = async (msgId: string, text: string) => {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(text);
      }
      setCopiedMsgId(msgId);
      window.setTimeout(() => {
        setCopiedMsgId((curr) => (curr === msgId ? null : curr));
      }, 1800);
    } catch {
      // 忽略剪贴板写入失败
    }
  };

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
        {activeThread && <span className="ws-mobile-title">{activeThread.title}</span>}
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
      ) : (
        <>
          <div
            ref={streamRef}
            className="ws-stream scroll-y"
            onScroll={handleStreamScroll}
          >
            <div className="ws-column">
              {isBlankCopilotView ? (
                <CopilotEmptyState
                  onSelectStarter={(starter) => {
                    isAtBottomRef.current = true;
                    onSendMessage(activeThread ? activeThread.id : null, starter);
                  }}
                  disabled={sendingMessage}
                />
              ) : !activeThread ? (
                <div className="ws-msg-list">
                  {pendingDraftMessage && (
                    <div className="ws-msg is-user">
                      <div className="ws-msg-author">
                        <span>{pendingDraftMessage.sender_name}</span>
                        <small>{pendingDraftMessage.timestamp}</small>
                      </div>
                      <div className="ws-msg-body">{pendingDraftMessage.text}</div>
                    </div>
                  )}

                  {activeTraceSteps.length > 0 && (
                    <AgentProcessTrace
                      steps={activeTraceSteps}
                      isRunning={sendingMessage && !hasDeltaStarted}
                      elapsedSeconds={traceElapsedSeconds}
                      defaultExpanded={!hasDeltaStarted}
                    />
                  )}

                  {streamingReplyText && (
                    <div className="ws-msg is-ai" data-testid="streaming-ai-message">
                      <div className="ws-msg-author">
                        <span>助手</span>
                        <small>正在回复</small>
                      </div>
                      <div className="ws-msg-body">
                        <MarkdownMessage content={streamingReplyText} streaming />
                      </div>
                    </div>
                  )}
                </div>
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

                  {activeThread.uncovered_scope_warning && (
                    <div
                      className="ws-uncovered-banner"
                      role="status"
                      data-testid="uncovered-scope-banner"
                    >
                      <AlertTriangle size={15} aria-hidden="true" />
                      <span>
                        {activeThread.uncovered_scope_message?.trim() ||
                          "该待审单所属用工企业/站点暂无专职覆盖人员，已兜底暴露给全局视野审批人"}
                      </span>
                    </div>
                  )}

                  {activeThread.read_only_reason && (
                    <div className="ws-readonly-banner" data-testid="thread-readonly-banner">
                      <Info size={15} />
                      <span>{activeThread.read_only_reason}</span>
                    </div>
                  )}

                  <div className="ws-msg-list">
                    {messages.map((msg, msgIdx) => {
                      const persistedTrace = msg.trace ?? null;
                      const persistedSteps = persistedTrace?.steps ?? [];
                      const memoryTrace = completedTracesByMsgId[msg.id];
                      const displayTrace =
                        persistedTrace && persistedSteps.length > 0
                          ? {
                              steps: persistedSteps.map((step) => ({
                                id: step.id,
                                label: step.label,
                                status: step.status,
                                kind: step.kind,
                                detail: step.detail ?? undefined,
                              })),
                              elapsedSeconds: persistedTrace.duration_seconds,
                              finishReason: persistedTrace.finish_reason ?? "completed",
                            }
                          : memoryTrace
                            ? {
                                steps: memoryTrace.steps,
                                elapsedSeconds: memoryTrace.elapsedSeconds,
                                finishReason: "completed" as const,
                              }
                            : null;
                      const isLastAiMessage =
                        msg.sender === "ai" && msgIdx === messages.length - 1;
                      const reasonMeta = getTraceFinishReasonMeta(displayTrace?.finishReason);
                      const showRetryBanner =
                        isLastAiMessage &&
                        reasonMeta.isInterrupted &&
                        !isReadOnly &&
                        !sendingMessage;
                      const interruptedBannerText = reasonMeta.bannerText;
                      const handleRetryContinue = () => {
                        let retryText = "请继续完成刚才未完成的回复";
                        for (let i = msgIdx - 1; i >= 0; i -= 1) {
                          if (messages[i]?.sender === "user" && messages[i].text.trim()) {
                            retryText = messages[i].text.trim();
                            break;
                          }
                        }
                        isAtBottomRef.current = true;
                        setShowScrollBottom(false);
                        onSendMessage(activeThread.id, retryText);
                      };
                      return (
                        <div key={msg.id} className={`ws-msg is-${msg.sender}`}>
                          {msg.sender === "system" ? (
                            <div className="ws-sys-notice">
                              <Check size={14} />
                              <span>{msg.text}</span>
                            </div>
                          ) : (
                            <>
                              <div className="ws-msg-author">
                                <span>
                                  {msg.sender === "ai" && msg.sender_name === "Wings 助手"
                                    ? "助手"
                                    : msg.sender_name}
                                </span>
                                <small>{msg.timestamp}</small>
                              </div>

                              {msg.sender === "ai" && displayTrace && (
                                <AgentProcessTrace
                                  steps={displayTrace.steps}
                                  isRunning={false}
                                  elapsedSeconds={displayTrace.elapsedSeconds}
                                  finishReason={displayTrace.finishReason}
                                  defaultExpanded={false}
                                />
                              )}

                              {msg.sender === "ai" ? (
                                <div className="ws-msg-body">
                                  <MarkdownMessage content={msg.text} />
                                </div>
                              ) : (
                                <div className="ws-msg-body">{msg.text}</div>
                              )}

                              {showRetryBanner && displayTrace && (
                                <div
                                  className="ws-interrupted-banner"
                                  data-testid="thread-interrupted-banner"
                                  data-finish-reason={displayTrace.finishReason}
                                >
                                  <span className="ws-interrupted-text">
                                    <AlertCircle size={14} aria-hidden="true" />
                                    <span>{interruptedBannerText}</span>
                                  </span>
                                  <button
                                    type="button"
                                    className="ws-retry-btn"
                                    data-testid="thread-retry-continue-btn"
                                    onClick={handleRetryContinue}
                                  >
                                    <RotateCcw size={13} aria-hidden="true" />
                                    <span>重试 / 继续</span>
                                  </button>
                                </div>
                              )}

                              {msg.sender === "ai" && msg.text.trim() && (
                                <div className="ws-msg-actions">
                                  <button
                                    type="button"
                                    className="ws-msg-copy-btn"
                                    onClick={() => void handleCopyMessage(msg.id, msg.text)}
                                    aria-label="复制回复内容"
                                  >
                                    {copiedMsgId === msg.id ? (
                                      <>
                                        <Check size={12} />
                                        <span>已复制</span>
                                      </>
                                    ) : (
                                      <>
                                        <Copy size={12} />
                                        <span>复制内容</span>
                                      </>
                                    )}
                                  </button>
                                </div>
                              )}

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
                                  onConfirm={(payload) =>
                                    onResolveConfirmCard(
                                      activeThread.id,
                                      msg.action_confirm!,
                                      payload,
                                    )
                                  }
                                />
                              )}
                            </>
                          )}
                        </div>
                      );
                    })}

                    {activeTraceSteps.length > 0 && (
                      <AgentProcessTrace
                        steps={activeTraceSteps}
                        isRunning={sendingMessage && !hasDeltaStarted}
                        elapsedSeconds={traceElapsedSeconds}
                        defaultExpanded={!hasDeltaStarted}
                      />
                    )}

                    {streamingReplyText && (
                      <div className="ws-msg is-ai" data-testid="streaming-ai-message">
                        <div className="ws-msg-author">
                          <span>助手</span>
                          <small>正在回复</small>
                        </div>
                        <div className="ws-msg-body">
                          <MarkdownMessage content={streamingReplyText} streaming />
                        </div>
                      </div>
                    )}
                  </div>

                  <EvidenceCollapse
                    summary={evidenceSummary}
                    items={evidenceItems}
                    expanded={evidenceExpanded}
                    onToggle={() => {
                      if (activeThread) {
                        onToggleEvidence(activeThread.id);
                      }
                    }}
                  />

                  {activeThread.draft && !activeThread.read_only_reason && (
                    <InlineDraftCard
                      key={activeThread.draft.approval_id}
                      draft={activeThread.draft}
                      content={draftContent}
                      editedByHuman={draftEditedByHuman}
                      confirming={confirmingDraft}
                      onChangeContent={(nextText) =>
                        onUpdateDraftText(activeThread.id, nextText)
                      }
                      onConfirm={(edits, note) => onConfirmPrimary(activeThread.id, edits, note)}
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

          {showScrollBottom && (
            <button
              type="button"
              className="ws-scroll-bottom-btn"
              aria-label="回到底部"
              onClick={() => scrollToBottom("smooth")}
            >
              <ArrowDown size={15} />
            </button>
          )}

          <div className="ws-composer-wrap">
            {sendingMessage && runDisconnected && (
              <div className="ws-stopping-banner" role="status">
                <span>连接已断开，已保留当前进度</span>
                <button className="ws-reconnect-button" type="button" onClick={onReconnectRun}>
                  重连
                </button>
              </div>
            )}
            {sendingMessage && effectiveStopping && !runDisconnected && (
              <div className="ws-stopping-banner" data-testid="workspace-stopping-banner">
                <span>正在停止…，正在等待后台收尾并保存当前进度</span>
              </div>
            )}
            <form ref={formRef} className="ws-composer-pill" onSubmit={handleSubmit}>
              <label htmlFor="workspace-composer-input" className="ws-sr-only">
                输入工作指令或问题
              </label>
              <textarea
                id="workspace-composer-input"
                className="ws-composer-input"
                data-testid="workspace-composer-input"
                rows={1}
                value={composer}
                disabled={isReadOnly || sendingMessage}
                onChange={(e) => setComposer(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    if (e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229) {
                      return;
                    }
                    formRef.current?.requestSubmit();
                  }
                }}
                placeholder={
                  isReadOnly
                    ? "当前工作会话为只读状态，不可发起操作指令"
                    : activeThread?.draft
                      ? "告诉 AI 怎么改（如“语气柔和点，加上明晚补发”），或继续追问历史记录…"
                      : "直接输入问题、粘贴招聘文案，或让 AI 追加更正说明…"
                }
              />
              {sendingMessage && onStopStreaming ? (
                <button
                  type="button"
                  className={`ws-send-circle is-stop ${effectiveStopping ? "is-stopping" : ""}`}
                  data-testid="workspace-composer-stop"
                  onClick={onStopStreaming}
                  disabled={effectiveStopping}
                  aria-label={effectiveStopping ? "正在停止…" : "停止生成"}
                  title={effectiveStopping ? "正在停止…" : "停止生成"}
                >
                  <Square size={12} fill="currentColor" />
                </button>
              ) : (
                <button
                  type="submit"
                  className="ws-send-circle"
                  data-testid="workspace-composer-send"
                  disabled={isReadOnly || sendingMessage || !composer.trim()}
                  aria-label="发送指令"
                >
                  <ArrowUp size={16} />
                </button>
              )}
            </form>
          </div>
        </>
      )}
    </main>
  );
}
