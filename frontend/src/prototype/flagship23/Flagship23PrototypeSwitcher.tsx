/**
 * 旗舰 2 & 3 一次性原型底部悬浮切换器（严格仅在 import.meta.env.DEV 下渲染）。
 *
 * - 支持左右箭头按钮与键盘 ← / → 切换 ?variant=A|B|C（聚焦表单控件或 Tab 列表时自动避让）
 * - 内置默认折叠的「9 场景压测沙盒」与「实时状态透视」入口
 */

import { useEffect, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Database,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import {
  FLAGSHIP23_VARIANTS,
  SCENARIO_PRESETS,
  type Flagship23State,
  type ScenarioPresetId,
  type VariantKey,
} from "./flagship23State";

interface Flagship23PrototypeSwitcherProps {
  current: VariantKey;
  onSelectVariant: (next: VariantKey) => void;
  state: Flagship23State;
  onSelectPreset: (preset: ScenarioPresetId) => void;
  onSimulateInternalClosed: () => void;
  onSimulateReupload: () => void;
  onOpenStateInspector: () => void;
  onReset: () => void;
}

const PRESET_GROUPS = [
  "旗舰 2 · 非标需求与防假外包",
  "旗舰 3 · 关账对账与四流体检",
] as const;

export function Flagship23PrototypeSwitcher({
  current,
  onSelectVariant,
  state,
  onSelectPreset,
  onSimulateInternalClosed,
  onSimulateReupload,
  onOpenStateInspector,
  onReset,
}: Flagship23PrototypeSwitcherProps) {
  const [sandboxOpen, setSandboxOpen] = useState(false);

  const currentIdx = Math.max(
    0,
    FLAGSHIP23_VARIANTS.findIndex((item) => item.key === current),
  );
  const currentMeta = FLAGSHIP23_VARIANTS[currentIdx]!;

  const cycle = (delta: number) => {
    const len = FLAGSHIP23_VARIANTS.length;
    const nextIdx = (currentIdx + delta + len) % len;
    onSelectVariant(FLAGSHIP23_VARIANTS[nextIdx]!.key);
  };

  useEffect(() => {
    const handleKey = (evt: KeyboardEvent) => {
      const target = evt.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.getAttribute("role") === "tab" ||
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
    <div className="b-switcher-anchor" role="region" aria-label="原型方案与场景压测切换器">
      {sandboxOpen && (
        <div className="b-sandbox-popover" data-testid="f23-sandbox-popover">
          <div className="b-sandbox-head">
            <div>
              <strong>B 端旗舰 2 & 3 场景沙盒（非产品 UI · 纯内存状态机）</strong>
              <span className="b-sandbox-sub">
                点击任一场景即刻切入对应交互状态 · 当前方案：{currentMeta.key}（{currentMeta.name}）
              </span>
            </div>
            <button type="button" className="b-btn-ghost b-btn-sm" onClick={onReset}>
              <RotateCcw size={12} /> 重置默认
            </button>
          </div>

          <div className="b-sandbox-quick-events">
            <button
              type="button"
              className="b-sandbox-event-btn"
              onClick={() => {
                onSimulateReupload();
                setSandboxOpen(false);
              }}
            >
              <RefreshCw size={13} /> 模拟二次上传修正表（保护已核销项）
            </button>
            <button
              type="button"
              className="b-sandbox-event-btn"
              onClick={() => {
                onSimulateInternalClosed();
                setSandboxOpen(false);
              }}
            >
              <Sparkles size={13} /> 模拟内部双轨闭环 → 免重传预确认
            </button>
            <button
              type="button"
              className="b-sandbox-event-btn"
              onClick={() => {
                onOpenStateInspector();
                setSandboxOpen(false);
              }}
            >
              <Database size={13} /> 透视实时领域状态与审计轨迹
            </button>
          </div>

          <div className="b-sandbox-groups">
            {PRESET_GROUPS.map((group) => (
              <div key={group} className="b-sandbox-group">
                <span className="b-sandbox-group-title">{group}</span>
                <div className="b-sandbox-pill-grid">
                  {SCENARIO_PRESETS.filter((p) => p.group === group).map((preset) => (
                    <button
                      key={preset.id}
                      type="button"
                      title={preset.description}
                      className={`b-sandbox-pill ${
                        state.activeScenario === preset.id ? "is-active" : ""
                      }`}
                      onClick={() => {
                        onSelectPreset(preset.id);
                        setSandboxOpen(false);
                      }}
                    >
                      {preset.label}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="b-switcher-pill">
        <button
          type="button"
          className="b-sw-arrow"
          aria-label="上一个原型方案（键盘左箭头）"
          onClick={() => cycle(-1)}
        >
          <ChevronLeft size={16} />
        </button>

        <div className="b-sw-center" title={currentMeta.tagline}>
          <span className="b-sw-key">方案 {currentMeta.key}</span>
          <span className="b-sw-name">{currentMeta.name}</span>
          <span className="b-sw-hint">← / →</span>
        </div>

        <button
          type="button"
          className="b-sw-arrow"
          aria-label="下一个原型方案（键盘右箭头）"
          onClick={() => cycle(1)}
        >
          <ChevronRight size={16} />
        </button>

        <span className="b-sw-divider" aria-hidden="true" />

        <button
          type="button"
          className={`b-sw-tool ${sandboxOpen ? "is-active" : ""}`}
          aria-expanded={sandboxOpen}
          onClick={() => setSandboxOpen((v) => !v)}
        >
          <SlidersHorizontal size={13} />
          <span>9 场景沙盒</span>
        </button>

        <button
          type="button"
          className="b-sw-tool"
          onClick={onOpenStateInspector}
        >
          <Database size={13} />
          <span>状态透视</span>
        </button>
      </div>
    </div>
  );
}
