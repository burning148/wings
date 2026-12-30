/**
 * 旗舰 1 一次性原型底部悬浮切换器（严格仅在 import.meta.env.DEV 下渲染）。
 *
 * - 支持左右箭头按钮与键盘 ← / → 切换 ?variant=A|B|C（聚焦输入框时自动跳过）
 * - 内置默认折叠的「场景沙盒」浮层：一键跳入 3 组压测场景、触发 24h 超时与挂起追补防盲批
 */

import { useEffect, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Clock,
  FilePlus2,
  RotateCcw,
  SlidersHorizontal,
} from "lucide-react";
import {
  FLAGSHIP1_VARIANTS,
  SCENARIO_PRESETS,
  type Flagship1State,
  type ScenarioPresetId,
  type VariantKey,
} from "./flagship1State";

interface Flagship1PrototypeSwitcherProps {
  current: VariantKey;
  onSelectVariant: (next: VariantKey) => void;
  state: Flagship1State;
  onSelectPreset: (preset: ScenarioPresetId) => void;
  onSimulateTimeout24h: () => void;
  onSimulateStaleAppend: () => void;
  onReset: () => void;
}

const PRESET_GROUPS = [
  "主干闭环与防重",
  "异步并发边界",
  "合规安全特殊分支",
] as const;

export function Flagship1PrototypeSwitcher({
  current,
  onSelectVariant,
  state,
  onSelectPreset,
  onSimulateTimeout24h,
  onSimulateStaleAppend,
  onReset,
}: Flagship1PrototypeSwitcherProps) {
  const [sandboxOpen, setSandboxOpen] = useState(false);

  const currentIdx = Math.max(
    0,
    FLAGSHIP1_VARIANTS.findIndex((item) => item.key === current),
  );
  const currentMeta = FLAGSHIP1_VARIANTS[currentIdx]!;

  const cycle = (delta: number) => {
    const len = FLAGSHIP1_VARIANTS.length;
    const nextIdx = (currentIdx + delta + len) % len;
    onSelectVariant(FLAGSHIP1_VARIANTS[nextIdx]!.key);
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

  const hasPendingSv = Object.values(state.siteVerifications).some((s) => s.status === "pending");
  const hasPendingApproval = Object.values(state.approvalRequests).some(
    (a) => a.status === "pending",
  );

  return (
    <div className="f1-switcher-anchor" role="region" aria-label="原型方案与场景切换器">
      {sandboxOpen && (
        <div className="f1-sandbox-popover" data-testid="f1-sandbox-popover">
          <div className="f1-sandbox-head">
            <div>
              <strong>场景压测沙盒（非产品 UI · 纯内存三端联动）</strong>
              <span className="f1-sandbox-sub">点击任一场景即刻跳转对应端与状态</span>
            </div>
            <button type="button" className="f1-mini-btn" onClick={onReset}>
              <RotateCcw size={12} />
              重置主干
            </button>
          </div>

          <div className="f1-sandbox-quick-events">
            <button
              type="button"
              className="f1-sandbox-event-btn"
              disabled={!hasPendingSv}
              onClick={() => {
                onSimulateTimeout24h();
                setSandboxOpen(false);
              }}
            >
              <Clock size={13} />
              推进在途站点核认满 24h 超时
            </button>
            <button
              type="button"
              className="f1-sandbox-event-btn"
              disabled={!hasPendingApproval}
              onClick={() => {
                onSimulateStaleAppend();
                setSandboxOpen(false);
              }}
            >
              <FilePlus2 size={13} />
              触发挂起期 C 端追补（防盲批锁）
            </button>
          </div>

          <div className="f1-sandbox-groups">
            {PRESET_GROUPS.map((group) => (
              <div key={group} className="f1-sandbox-group">
                <span className="f1-sandbox-group-title">{group}</span>
                <div className="f1-sandbox-pill-grid">
                  {SCENARIO_PRESETS.filter((p) => p.group === group).map((preset) => (
                    <button
                      key={preset.id}
                      type="button"
                      title={preset.description}
                      className={`f1-sandbox-pill ${state.activeScenario === preset.id ? "is-active" : ""}`}
                      onClick={() => {
                        onSelectPreset(preset.id);
                        setSandboxOpen(false);
                      }}
                    >
                      {preset.shortLabel}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="f1-switcher-bar" data-testid="f1-switcher-bar">
        <button
          type="button"
          className="f1-sw-arrow"
          aria-label="上一套原型方案"
          onClick={() => cycle(-1)}
        >
          <ChevronLeft size={15} />
        </button>

        <div className="f1-sw-label" title={currentMeta.shortDesc}>
          <span className="f1-sw-badge">原型</span>
          <strong>
            {currentMeta.key}（{currentMeta.name}）
          </strong>
        </div>

        <button
          type="button"
          className="f1-sw-arrow"
          aria-label="下一套原型方案"
          onClick={() => cycle(1)}
        >
          <ChevronRight size={15} />
        </button>

        <span className="f1-sw-divider" aria-hidden="true" />

        <button
          type="button"
          className={`f1-sw-sandbox-btn ${sandboxOpen ? "is-open" : ""}`}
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
