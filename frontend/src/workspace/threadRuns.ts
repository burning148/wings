import type { CopilotDraftPayload } from "../api/copilot";
import type { AgentTraceStep, ProgressMeta } from "../api/sse";
import {
  fetchWorkspaceThreadDetail,
  openWorkThreadStream,
  stopThreadRun,
  type TraceFinishReason,
  type WorkThreadDetail,
  type WorkThreadMessageView,
  type WorkThreadStreamEvent,
  type WorkThreadStreamSource,
  type WorkThreadSummary,
} from "../api/workspace";

const NEW_THREAD = "__pending_new__";
const STORAGE_KEY = "wings_active_run_snapshots_v2";
const RETRY_DELAYS = [300, 800, 1500];

interface RunProgress {
  cursor?: string;
  steps: AgentTraceStep[];
  text: string;
  startedAt: number;
}

export interface ThreadRunView extends RunProgress {
  phase: "connecting" | "streaming" | "detached" | "disconnected";
  stopping: boolean;
  optimisticMessage?: WorkThreadMessageView;
}

interface Run {
  threadId: string | null;
  source: WorkThreadStreamSource;
  view: ThreadRunView;
  restored?: RunProgress;
  connection?: AbortController;
  retry?: number;
  revision: number;
  stop: "none" | "requested" | "accepted";
  terminal?: Extract<WorkThreadStreamEvent, { type: "done" }>;
  sent: boolean;
  created: boolean;
}

type RunUpdate =
  | { type: "created"; threadId: string; title: string; focused: boolean }
  | { type: "detail"; thread: WorkThreadDetail }
  | {
      type: "finished";
      thread: WorkThreadDetail;
      draft?: CopilotDraftPayload | null;
      reason?: TraceFinishReason;
      trace: { steps: AgentTraceStep[]; elapsedSeconds: number };
      sent: boolean;
      created: boolean;
    }
  | { type: "warning"; message: string; refresh?: boolean }
  | { type: "unauthorized" };

function parseCursor(cursor?: string) {
  const match = cursor?.match(/^([^:]+):([0-9]+)$/);
  return match ? { runId: match[1], sequence: Number(match[2]) } : undefined;
}

function progressStep(steps: AgentTraceStep[], text: string, meta: ProgressMeta): AgentTraceStep[] {
  const id = meta.stepId ?? `step-${text}`;
  const status = meta.status ?? "running";
  const kind = meta.kind ?? "thinking";
  const next = steps.map((step) => {
    if (step.id === id) return { id, label: text, status, kind, detail: meta.detail ?? step.detail };
    if (status === "running" && step.status === "running" && step.kind !== "tool") {
      return { ...step, status: "done" as const };
    }
    return step;
  });
  if (!next.some((step) => step.id === id)) next.push({ id, label: text, status, kind, detail: meta.detail });
  return next;
}

function newProgress(): RunProgress {
  return { steps: [], text: "", startedAt: Date.now() };
}

function isRunning(thread: Pick<WorkThreadDetail, "is_running" | "run_status">) {
  return thread.is_running || thread.run_status === "stopping";
}

function readSnapshots(accountId: string | null): Record<string, RunProgress> {
  try {
    window.sessionStorage.removeItem("wings_active_run_snapshots_v1");
    const storage = window.sessionStorage.getItem(STORAGE_KEY);
    const value = storage ? JSON.parse(storage) : null;
    if (accountId && value?.accountId === accountId && value.runs && typeof value.runs === "object") {
      return Object.fromEntries(
        Object.entries(value.runs as Record<string, RunProgress>).filter(([, run]) =>
          run && typeof run.cursor === "string" && parseCursor(run.cursor) &&
          typeof run.text === "string" && Array.isArray(run.steps) && typeof run.startedAt === "number",
        ),
      );
    }
    window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // 浏览器禁用存储时，当前页面仍可使用内存续流。
  }
  return {};
}

export class WorkThreadRuns {
  private accountId: string | null = null;
  private selected: string | null | undefined;
  private runs = new Map<string, Run>();
  private stopRequests = new Set<string>();
  private snapshots: Record<string, RunProgress> = {};
  private views = new Map<string, ThreadRunView>();
  private listeners = new Set<() => void>();
  private report?: (update: RunUpdate) => void;

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  getSnapshot = () => this.views;

  observe(listener: (update: RunUpdate) => void) {
    this.report = listener;
    return () => { this.report = undefined; };
  }

  setAccount(accountId: string | null) {
    if (this.accountId === accountId) return;
    this.reset();
    this.accountId = accountId;
    this.snapshots = readSnapshots(accountId);
  }

  reset = () => {
    for (const run of this.runs.values()) this.release(run);
    this.runs.clear();
    this.stopRequests = new Set();
    this.selected = undefined;
    this.accountId = null;
    this.snapshots = {};
    this.publish();
    // 登录初始化需要保留同一账号刷新前的快照，退出时由 clearAccount 清理。
  };

  clearAccount = () => {
    this.reset();
    this.writeSnapshots();
  };

  viewThread = (threadId: string | null | undefined) => {
    this.selected = threadId;
    for (const run of this.runs.values()) {
      // 首帧携带会话 ID。先接收首帧，才能迁移运行状态或兑现停止请求。
      if (run.threadId === null || run.threadId === threadId || run.stop === "requested") continue;
      this.release(run);
      if (run.view.phase !== "disconnected") run.view = { ...run.view, phase: "detached" };
    }
    this.publish();
  };

  open(detail: WorkThreadDetail) {
    this.viewThread(detail.id);
    const existing = this.runs.get(detail.id);
    if (isRunning(detail)) {
      const run = existing ?? this.create(detail.id, { kind: "resume", threadId: detail.id });
      if (!existing) run.restored = this.snapshots[detail.id];
      if (detail.run_status === "stopping" && run.stop !== "requested") run.stop = "accepted";
      this.change(run, { stopping: run.stop !== "none" });
      if (!run.connection && run.retry === undefined && run.stop !== "requested") {
        void this.connect(run, { kind: "resume", threadId: detail.id });
      }
      return;
    }
    if (existing?.connection || this.stopRequests.has(detail.id)) return;
    if (existing) this.remove(existing);
    else this.deleteSnapshot(detail.id);
    if (detail.category !== "Copilot" && detail.status === "chatting") {
      const run = this.create(detail.id, { kind: "progress", threadId: detail.id });
      run.view.steps = progressStep([], "正在核查业务台账与合规规则…", { stepId: "chatting-init" });
      void this.connect(run, run.source);
    }
  }

  reconcileList(rows: WorkThreadSummary[]) {
    for (const row of rows) {
      const run = this.runs.get(row.id);
      if (run && !isRunning(row) && row.id !== this.selected &&
          !run.connection && !this.stopRequests.has(row.id)) {
        this.remove(run);
      } else if (!run && !isRunning(row) && row.id !== this.selected) {
        this.deleteSnapshot(row.id);
      }
    }
  }

  send(threadId: string | null, category: WorkThreadDetail["category"], message: WorkThreadMessageView) {
    const key = threadId ?? NEW_THREAD;
    if (!this.accountId || this.runs.has(key) || this.stopRequests.has(key)) return false;
    const source: WorkThreadStreamSource = threadId === null
      ? { kind: "new" }
      : { kind: category === "Copilot" ? "copilot" : "command", threadId };
    const run = this.create(threadId, source);
    run.sent = true;
    run.view = {
      ...run.view,
      steps: progressStep([], category === "Copilot"
        ? "正在只读检索业务记录与合规口径…" : "正在处理你的指令并复检合规边界…", { stepId: "init" }),
      optimisticMessage: threadId === null ? message : undefined,
    };
    this.deleteSnapshot(key);
    void this.connect(run, source, 0, message.text);
    return true;
  }

  reconnect(threadId: string) {
    const run = this.runs.get(threadId);
    if (run?.view.phase === "disconnected" && !run.connection) {
      void this.connect(run, { kind: "resume", threadId });
    }
  }

  stop(threadId: string | null) {
    const run = this.runs.get(threadId ?? NEW_THREAD);
    if (!run || run.stop !== "none") return;
    run.stop = "requested";
    this.change(run, { stopping: true });
    if (run.threadId) void this.requestStop(run, run.threadId);
  }

  private publish() {
    this.views = new Map([...this.runs].map(([id, run]) => [id, run.view]));
    this.listeners.forEach((listener) => listener());
  }

  private create(threadId: string | null, source: WorkThreadStreamSource): Run {
    const run: Run = {
      threadId,
      source,
      view: { ...newProgress(), phase: "connecting", stopping: false },
      stop: "none",
      revision: 0,
      sent: false,
      created: false,
    };
    this.runs.set(threadId ?? NEW_THREAD, run);
    return run;
  }

  private owns(run: Run) {
    return this.runs.get(run.threadId ?? NEW_THREAD) === run;
  }

  private change(run: Run, change: Partial<ThreadRunView>) {
    run.view = { ...run.view, ...change };
    this.publish();
  }

  private writeSnapshots() {
    try {
      if (this.accountId && Object.keys(this.snapshots).length) {
        window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify({
          accountId: this.accountId, runs: this.snapshots,
        }));
      } else {
        window.sessionStorage.removeItem(STORAGE_KEY);
        window.sessionStorage.removeItem("wings_active_run_snapshots_v1");
      }
    } catch {
      // 存储不可用时保留内存中的续流进度。
    }
  }

  private deleteSnapshot(threadId: string) {
    if (!(threadId in this.snapshots)) return;
    delete this.snapshots[threadId];
    this.writeSnapshots();
  }

  private release(run: Run) {
    const connection = run.connection;
    run.connection = undefined;
    connection?.abort();
    if (run.retry !== undefined) {
      window.clearTimeout(run.retry);
      run.retry = undefined;
    }
  }

  private remove(run: Run) {
    if (!this.owns(run)) return;
    this.release(run);
    this.runs.delete(run.threadId ?? NEW_THREAD);
    if (run.threadId) this.deleteSnapshot(run.threadId);
    this.publish();
  }

  private finish(run: Run, thread: WorkThreadDetail, draft?: CopilotDraftPayload | null, reason?: TraceFinishReason) {
    const trace = {
      steps: run.view.steps.map((step) => ({ ...step, status: "done" as const })),
      elapsedSeconds: Math.max(0, (Date.now() - run.view.startedAt) / 1000),
    };
    this.remove(run);
    this.report?.({ type: "finished", thread, draft, reason, trace, sent: run.sent, created: run.created });
  }

  private applyFrame(run: Run, event: WorkThreadStreamEvent, cursor?: string) {
    if (event.type === "created" && (run.threadId !== null || this.runs.has(event.threadId))) return false;
    if (event.type === "done" && run.threadId !== event.thread.id) return false;
    if (event.type === "created") {
      this.runs.delete(NEW_THREAD);
      run.threadId = event.threadId;
      run.created = true;
      this.runs.set(event.threadId, run);
    }
    if (event.type === "done") {
      if (this.stopRequests.has(event.thread.id)) {
        // 停止响应返回前保留发送禁用态，避免同一标签页发起新一轮。
        run.terminal = event;
        this.release(run);
        this.deleteSnapshot(event.thread.id);
        return true;
      }
      this.finish(run, event.thread, event.draft, event.finishReason);
      return true;
    }
    if (event.type === "error") return true;

    const progress = { ...run.view, phase: "streaming" as const };
    if (event.type === "progress") progress.steps = progressStep(progress.steps, event.text, event.meta);
    if (event.type === "delta") {
      progress.text += event.text;
      progress.steps = progress.steps.map((step) => step.status === "done" ? step : { ...step, status: "done" });
    }
    if (cursor) progress.cursor = cursor;
    if (run.threadId && progress.cursor) {
      const { cursor, startedAt, steps, text } = progress;
      this.snapshots[run.threadId] = { cursor, startedAt, steps, text };
      this.writeSnapshots();
    }
    this.change(run, progress);
    if (event.type === "created") {
      const focused = this.selected === null;
      if (focused) this.selected = event.threadId;
      this.report?.({ ...event, focused });
      if (run.stop === "requested") void this.requestStop(run, event.threadId);
      else if (!focused) {
        this.release(run);
        this.change(run, { phase: "detached" });
      }
    }
    return true;
  }

  private async connect(run: Run, source: WorkThreadStreamSource, attempt = 0, content?: string) {
    const controller = new AbortController();
    run.connection = controller;
    run.revision += 1;
    this.change(run, { phase: "connecting" });
    const current = () => this.owns(run) && run.connection === controller;
    let connectionRunId: string | undefined;
    let failure: { message: string; status?: number } | undefined;
    let terminalError = false;
    await openWorkThreadStream(source, {
      content,
      cursor: source.kind === "resume" ? run.restored?.cursor ?? run.view.cursor : undefined,
      signal: controller.signal,
      onError: (message, status) => { failure = { message, status }; },
      onEvent: (event, rawCursor) => {
        if (!current() || terminalError) return;
        if (event.type === "done" && run.threadId !== event.thread.id) return;
        const incoming = parseCursor(rawCursor);
        if (incoming && connectionRunId && connectionRunId !== incoming.runId) return;
        const previous = parseCursor(run.restored?.cursor ?? run.view.cursor);
        if (!connectionRunId && incoming) {
          if (previous && previous.runId !== incoming.runId) {
            // 后端遇到跨运行游标会从当前运行起点回放。
            if (run.threadId) this.deleteSnapshot(run.threadId);
            run.view = { ...run.view, ...newProgress(), cursor: undefined };
          } else if (run.restored) {
            this.change(run, { ...run.restored, phase: "streaming" });
          }
          run.restored = undefined;
          connectionRunId = incoming.runId;
        }
        if (incoming && previous?.runId === incoming.runId && incoming.sequence <= previous.sequence) return;
        if (this.applyFrame(run, event, incoming ? rawCursor : undefined) && event.type === "error") {
          terminalError = true;
          failure = { message: event.message };
        }
      },
    });
    if (!current()) return;
    run.connection = undefined;
    if (failure?.status === 401) {
      this.report?.({ type: "unauthorized" });
      return;
    }
    if (run.threadId === null) {
      this.remove(run);
      this.report?.({
        type: "warning",
        message: run.stop === "requested"
          ? "连接已断开，暂时无法确认是否停止"
          : failure?.message ?? "未收到工作会话创建结果，请查看会话列表",
        refresh: true,
      });
      return;
    }
    if (source.kind === "progress" || failure?.status === 403) {
      this.remove(run);
      if (failure) this.report?.({ type: "warning", message: failure.message });
      return;
    }
    if (run.stop === "requested") return;
    const delay = RETRY_DELAYS[attempt];
    if (!terminalError && !failure?.status && delay !== undefined && this.selected === run.threadId) {
      const threadId = run.threadId;
      run.retry = window.setTimeout(() => {
        run.retry = undefined;
        void this.connect(run, { kind: "resume", threadId }, attempt + 1);
      }, delay);
      return;
    }
    await this.checkDetail(run, run.threadId, failure?.status === 404 ? undefined : failure?.message);
  }

  private async checkDetail(run: Run, threadId: string, message?: string) {
    const revision = run.revision;
    const result = await fetchWorkspaceThreadDetail(threadId).catch(() => null);
    if (!this.owns(run) || run.revision !== revision || run.connection || run.stop === "requested") return;
    if (result?.status === 401) {
      this.report?.({ type: "unauthorized" });
      return;
    }
    if (result?.data && !isRunning(result.data)) {
      const resultDetail = result.data;
      const reason = resultDetail.messages?.filter((message) => message.sender === "ai").at(-1)?.trace?.finish_reason;
      this.finish(run, resultDetail, undefined, reason);
      if (message) this.report?.({ type: "warning", message });
      return;
    }
    if (result?.status === 403 || result?.status === 404) {
      this.remove(run);
      this.report?.({ type: "warning", message: result.errorDetail ?? "无法访问该工作会话", refresh: true });
      return;
    }
    if (result?.data) {
      run.stop = result.data.run_status === "stopping" ? "accepted" : "none";
      this.report?.({ type: "detail", thread: result.data });
    }
    this.change(run, { phase: "disconnected", stopping: run.stop !== "none" });
  }

  private async requestStop(run: Run, threadId: string) {
    const requests = this.stopRequests;
    if (!this.owns(run) || requests.has(threadId)) return;
    requests.add(threadId);
    const result = await stopThreadRun(threadId).catch(() => null);
    requests.delete(threadId);
    if (!this.owns(run)) return;
    if (result?.status === 401) {
      this.report?.({ type: "unauthorized" });
      return;
    }
    if (run.terminal) {
      const { thread, draft, finishReason } = run.terminal;
      this.finish(run, thread, draft, finishReason);
      return;
    }
    if (!result?.data) {
      run.stop = "none";
      this.change(run, { stopping: false });
      this.report?.({ type: "warning", message: result?.errorDetail ?? "暂时无法确认是否停止" });
      if (!run.connection) await this.checkDetail(run, threadId);
      return;
    }
    if (!isRunning(result.data)) {
      const resultDetail = result.data;
      const reason = resultDetail.messages?.filter((message) => message.sender === "ai").at(-1)?.trace?.finish_reason;
      this.finish(run, resultDetail, undefined, reason);
      return;
    }
    run.stop = result.data.run_status === "stopping" ? "accepted" : "none";
    this.report?.({ type: "detail", thread: result.data });
    this.release(run);
    this.change(run, { stopping: run.stop !== "none", phase: "detached" });
    if (this.selected === threadId) void this.connect(run, { kind: "resume", threadId });
  }

  activeView(views: ReadonlyMap<string, ThreadRunView>, threadId: string | null) {
    return views.get(threadId ?? NEW_THREAD);
  }
}
