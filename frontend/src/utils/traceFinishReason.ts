import type { TraceFinishReason } from "../api/workspace";

export interface TraceFinishReasonMeta {
  /** 是否属于异常中断态（可展示「重试 / 继续」）。 */
  isInterrupted: boolean;
  /** 是否属于人工显式停止态。 */
  isStopped: boolean;
  /** 轨迹胶囊摘要文本（不含耗时后缀）。 */
  buildSummaryText: (stepCount: number) => string;
  /** 轨迹时间线底部的柔和说明文案（仅非 completed 态有值）。 */
  traceNoteText: string | null;
  /** 会话气泡下方的重试横幅文案（仅中断态有值）。 */
  bannerText: string | null;
  /** SSE 完成回调时的 toast 提醒文案（仅中断态有值）。 */
  toastText: string | null;
}

const TRACE_FINISH_REASON_META: Record<TraceFinishReason, TraceFinishReasonMeta> = {
  completed: {
    isInterrupted: false,
    isStopped: false,
    buildSummaryText: (stepCount) => `已完成 ${stepCount} 步核查`,
    traceNoteText: null,
    bannerText: null,
    toastText: null,
  },
  stopped: {
    isInterrupted: false,
    isStopped: true,
    buildSummaryText: (stepCount) => `已停止生成 · 已执行 ${stepCount} 步`,
    traceNoteText: "已停止生成",
    bannerText: null,
    toastText: null,
  },
  interrupted_by_restart: {
    isInterrupted: true,
    isStopped: false,
    buildSummaryText: (stepCount) => `服务更新已暂停 · 已执行 ${stepCount} 步`,
    traceNoteText: "服务更新重启，本次回复已暂停，可点击「重试 / 继续」恢复推进对话。",
    bannerText: "服务更新重启，本次回复已暂停，已保留当前进度。",
    toastText: "服务更新重启，本次回复已暂停，可点击「重试 / 继续」",
  },
  worker_crashed: {
    isInterrupted: true,
    isStopped: false,
    buildSummaryText: (stepCount) => `处理意外中断 · 已执行 ${stepCount} 步`,
    traceNoteText: "后台处理意外中断，已保留当前进度，可点击「重试 / 继续」恢复推进对话。",
    bannerText: "后台处理意外中断，已保留当前进度，可直接继续。",
    toastText: "后台处理意外中断，已保留当前进度，可点击「重试 / 继续」",
  },
};

export function getTraceFinishReasonMeta(
  reason: TraceFinishReason = "completed",
): TraceFinishReasonMeta {
  return TRACE_FINISH_REASON_META[reason] ?? TRACE_FINISH_REASON_META.completed;
}
