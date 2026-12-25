import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { CornerDownLeft, Loader2, Pin, Search, X } from "lucide-react";
import { fetchWorkspaceThreads, type WorkThreadSummary } from "../api/workspace";

interface ThreadSearchModalProps {
  open: boolean;
  initialQuery?: string;
  fallbackThreads: WorkThreadSummary[];
  onClose: () => void;
  onSelectThread: (threadId: string) => void;
  onUnauthorized?: () => void;
}

function highlightQuery(text: string, query: string): ReactNode {
  const q = query.trim();
  if (!q) {
    return text;
  }
  const lowerText = text.toLowerCase();
  const lowerQ = q.toLowerCase();
  const idx = lowerText.indexOf(lowerQ);
  if (idx < 0) {
    return text;
  }
  return (
    <>
      {text.slice(0, idx)}
      <mark className="ws-search-mark">{text.slice(idx, idx + q.length)}</mark>
      {text.slice(idx + q.length)}
    </>
  );
}

export function ThreadSearchModal({
  open,
  initialQuery = "",
  fallbackThreads,
  onClose,
  onSelectThread,
  onUnauthorized,
}: ThreadSearchModalProps) {
  const [query, setQuery] = useState(initialQuery);
  const [results, setResults] = useState<WorkThreadSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const reqSeqRef = useRef(0);
  const isComposingRef = useRef(false);
  const onCloseRef = useRef(onClose);
  const onUnauthorizedRef = useRef(onUnauthorized);
  onCloseRef.current = onClose;
  onUnauthorizedRef.current = onUnauthorized;

  useEffect(() => {
    if (!open) return;
    setQuery(initialQuery);
    setActiveIndex(0);
    setErrorText(null);
    const frame = window.requestAnimationFrame(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    });
    return () => {
      window.cancelAnimationFrame(frame);
    };
  }, [open, initialQuery]);

  const dedupedFallback = useMemo(() => {
    const seen = new Set<string>();
    const out: WorkThreadSummary[] = [];
    for (const item of fallbackThreads) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      out.push(item);
    }
    return out.slice(0, 12);
  }, [fallbackThreads]);

  const dedupedFallbackRef = useRef(dedupedFallback);
  dedupedFallbackRef.current = dedupedFallback;

  useEffect(() => {
    if (!open || query.trim()) return;
    setResults(dedupedFallback);
    setLoading(false);
    setErrorText(null);
    setActiveIndex((prev) =>
      dedupedFallback.length === 0 ? 0 : Math.min(prev, dedupedFallback.length - 1),
    );
  }, [open, query, dedupedFallback]);

  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (!trimmed) {
      reqSeqRef.current += 1;
      setResults(dedupedFallbackRef.current);
      setLoading(false);
      setErrorText(null);
      setActiveIndex(0);
      return;
    }

    const seq = ++reqSeqRef.current;
    setLoading(true);
    setErrorText(null);

    const timer = window.setTimeout(() => {
      void (async () => {
        const res = await fetchWorkspaceThreads(trimmed, "active", { limit: 20 });
        if (seq !== reqSeqRef.current) {
          return;
        }
        setLoading(false);
        if (res.status === 401) {
          onUnauthorizedRef.current?.();
          onCloseRef.current();
          return;
        }
        if (!res.ok || !res.data) {
          setResults([]);
          setErrorText(res.errorDetail ?? "检索失败，请稍后重试");
          return;
        }
        const seen = new Set<string>();
        const merged: WorkThreadSummary[] = [];
        for (const item of [
          ...(res.data.pinned ?? []),
          ...res.data.pending,
          ...res.data.recent,
        ]) {
          if (seen.has(item.id)) continue;
          seen.add(item.id);
          merged.push(item);
        }
        setResults(merged);
        setActiveIndex(0);
      })();
    }, 180);

    return () => {
      window.clearTimeout(timer);
    };
  }, [open, query]);

  useEffect(() => {
    if (!open || !listRef.current) return;
    const activeEl = listRef.current.querySelector<HTMLElement>(
      `[data-search-index="${activeIndex}"]`,
    );
    activeEl?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, open]);

  if (!open) {
    return null;
  }

  const handleSelect = (item: WorkThreadSummary) => {
    onSelectThread(item.id);
    onClose();
  };

  return (
    <div
      className="ws-search-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="快捷搜索工作会话"
      data-testid="thread-search-modal"
      onClick={onClose}
    >
      <div className="ws-search-modal" onClick={(e) => e.stopPropagation()}>
        <div className="ws-search-modal-head">
          <Search size={16} className="ws-search-modal-icon" aria-hidden="true" />
          <input
            ref={inputRef}
            type="text"
            className="ws-search-modal-input"
            data-testid="thread-search-modal-input"
            value={query}
            placeholder="搜索会话标题、自定义标题或历史消息正文…"
            aria-label="搜索会话标题或消息正文"
            onChange={(e) => setQuery(e.target.value)}
            onCompositionStart={() => {
              isComposingRef.current = true;
            }}
            onCompositionEnd={() => {
              isComposingRef.current = false;
            }}
            onKeyDown={(e) => {
              // 忽略中文输入法（IME）组词期间的回车与方向键，防止误触选中
              if (e.nativeEvent.isComposing || isComposingRef.current || e.keyCode === 229) {
                return;
              }
              if (e.key === "Escape") {
                e.preventDefault();
                onClose();
              } else if (e.key === "ArrowDown") {
                e.preventDefault();
                if (results.length > 0) {
                  setActiveIndex((prev) => (prev + 1) % results.length);
                }
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                if (results.length > 0) {
                  setActiveIndex((prev) => (prev - 1 + results.length) % results.length);
                }
              } else if (e.key === "Enter") {
                e.preventDefault();
                const target = results[activeIndex];
                if (target) {
                  handleSelect(target);
                }
              }
            }}
          />
          {loading ? (
            <Loader2 size={15} className="ws-spin" aria-hidden="true" />
          ) : (
            <button
              type="button"
              className="ws-search-modal-close"
              data-testid="thread-search-modal-close"
              onClick={onClose}
              aria-label="关闭搜索弹窗"
            >
              <X size={15} />
            </button>
          )}
        </div>

        <div
          ref={listRef}
          className="ws-search-modal-body scroll-y"
          role="listbox"
          aria-label="搜索结果"
        >
          {errorText ? (
            <div className="ws-search-modal-empty">{errorText}</div>
          ) : results.length === 0 ? (
            <div className="ws-search-modal-empty">
              {loading
                ? "正在检索会话与历史消息…"
                : query.trim()
                  ? "未找到匹配的会话或消息内容"
                  : "暂无可展示的近期会话"}
            </div>
          ) : (
            results.map((item, idx) => {
              const isSelected = idx === activeIndex;
              const previewText = item.match_snippet || item.subtitle;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  data-search-index={idx}
                  data-testid={`search-result-${item.id}`}
                  className={`ws-search-result-row ${isSelected ? "is-selected" : ""}`}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={() => handleSelect(item)}
                >
                  <span className={`ws-risk-dot tone-${item.risk_level}`} aria-hidden="true" />
                  <span className="ws-search-result-copy">
                    <span className="ws-search-result-top">
                      {item.is_pinned && (
                        <Pin size={11} className="ws-pin-badge" aria-label="已置顶" />
                      )}
                      <span className="ws-search-result-title">
                        {highlightQuery(item.title, query)}
                      </span>
                      <span className="ws-search-result-meta">{item.risk_label}</span>
                    </span>
                    {previewText && (
                      <span
                        className="ws-search-result-snippet"
                        data-testid={`search-result-snippet-${item.id}`}
                      >
                        {highlightQuery(previewText, query)}
                      </span>
                    )}
                  </span>
                  {isSelected && (
                    <CornerDownLeft size={13} className="ws-search-enter-hint" aria-hidden="true" />
                  )}
                </button>
              );
            })
          )}
        </div>

        <div className="ws-search-modal-foot">
          <span>
            <kbd>↑</kbd> <kbd>↓</kbd> 选择
          </span>
          <span>
            <kbd>Enter</kbd> 直达
          </span>
          <span>
            <kbd>Esc</kbd> 关闭
          </span>
        </div>
      </div>
    </div>
  );
}
