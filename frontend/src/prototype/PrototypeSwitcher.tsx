/**
 * 一次性原型底部悬浮切换器（严格仅在 import.meta.env.DEV 下渲染）。
 * 支持鼠标点击左右箭头、键盘 ←/→（忽略输入控件聚焦时）切换 ?variant=A|B|C，
 * 并提供默认收起的「场景沙盒」浮层以便实操验证边界态。
 */

import { useEffect, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Play,
  RotateCcw,
  SlidersHorizontal,
} from "lucide-react";
import {
  PROTOTYPE_VARIANTS,
  type PrototypeActions,
  type PrototypePhase,
  type PrototypeState,
  type PrototypeVariantKey,
} from "./multistepHitlData";

interface PrototypeSwitcherProps {
  current: PrototypeVariantKey;
  onSelect: (next: PrototypeVariantKey) => void;
  state: PrototypeState;
  actions: PrototypeActions;
}

const PHASE_SHORTCUTS: ReadonlyArray<{ phase: PrototypePhase; label: string }> = [
  { phase: "planning_running", label: "并行核查中" },
  { phase: "awaiting_step_1", label: "待审第 1 步" },
  { phase: "awaiting_step_2", label: "待审第 2 步" },
  { phase: "awaiting_step_3", label: "待审第 3 步" },
  { phase: "completed", label: "全部闭环" },
  { phase: "rejected_midway", label: "中途驳回" },
  { phase: "stale_conflict", label: "陈旧冲突" },
];

export function PrototypeSwitcher({
  current,
  onSelect,
  state,
  actions,
}: PrototypeSwitcherProps) {
  const [sandboxOpen, setSandboxOpen] = useState(false);

  const currentIdx = Math.max(
    0,
    PROTOTYPE_VARIANTS.findIndex((item) => item.key === current),
  );
  const currentMeta = PROTOTYPE_VARIANTS[currentIdx]!;

  const cycle = (delta: number) => {
    const len = PROTOTYPE_VARIANTS.length;
    const nextIdx = (currentIdx + delta + len) % len;
    onSelect(PROTOTYPE_VARIANTS[nextIdx]!.key);
  };

  useEffect(() => {
    const handleKey = (evt: KeyboardEvent) => {
      const target = evt.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (evt.key === "ArrowLeft") {
        evt.preventDefault();
        cycle(-1);
      } else if (evt.key === "ArrowRight") {
        evt.preventDefault();
        cycle(1);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  });

  if (!import.meta.env.DEV) {
    return null;
  }

  return (
    <div className="proto-switcher-anchor" role="region" aria-label="原型方案切换器">
      {sandboxOpen && (
        <div className="proto-sandbox-popover" data-testid="proto-sandbox-popover">
          <div className="proto-sandbox-head">
            <span>场景沙盒（纯内存 · 非产品界面）</span>
            <button
              type="button"
              className="proto-sandbox-mini-btn"
              onClick={() => {
                actions.reset();
              }}
            >
              <RotateCcw size={12} />
              重置
            </button>
          </div>

          <div className="proto-sandbox-row">
            <button
              type="button"
              className="proto-sandbox-pill is-accent"
              onClick={() => {
                actions.replayLiveFlow();
                setSandboxOpen(false);
              }}
            >
              <Play size={12} />
              重播实时规划扇出
            </button>
            <label className="proto-sandbox-toggle">
              <input
                type="checkbox"
                checked={state.simulatePartialTimeout}
                onChange={actions.togglePartialTimeout}
              />
              <span>模拟王强分支超时（Fail-Closed）</span>
            </label>
          </div>

          <div className="proto-sandbox-grid">
            {PHASE_SHORTCUTS.map((item) => (
              <button
                key={item.phase}
                type="button"
                className={`proto-sandbox-pill ${state.phase === item.phase ? "is-active" : ""}`}
                onClick={() => actions.jumpToPhase(item.phase)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="proto-switcher-bar" data-testid="proto-switcher-bar">
        <button
          type="button"
          className="proto-sw-arrow"
          aria-label="上一套原型方案"
          onClick={() => cycle(-1)}
        >
          <ChevronLeft size={15} />
        </button>

        <div className="proto-sw-label" title={currentMeta.shortDesc}>
          <span className="proto-sw-badge">原型</span>
          <strong>
            {currentMeta.key}（{currentMeta.name}）
          </strong>
        </div>

        <button
          type="button"
          className="proto-sw-arrow"
          aria-label="下一套原型方案"
          onClick={() => cycle(1)}
        >
          <ChevronRight size={15} />
        </button>

        <span className="proto-sw-divider" aria-hidden="true" />

        <button
          type="button"
          className={`proto-sw-sandbox-btn ${sandboxOpen ? "is-open" : ""}`}
          aria-expanded={sandboxOpen}
          onClick={() => setSandboxOpen((prev) => !prev)}
        >
          <SlidersHorizontal size={13} />
          场景沙盒
        </button>
      </div>
    </div>
  );
}
