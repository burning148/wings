import { Moon, Sun } from "lucide-react";
import { useColorScheme } from "../hooks/useColorScheme";

interface ThemeToggleButtonProps {
  className?: string;
  iconSize?: number;
}

/**
 * 浅色 / 暗黑模式一键切换按钮。
 */
export function ThemeToggleButton({
  className = "ws-icon-btn",
  iconSize = 15,
}: ThemeToggleButtonProps) {
  const { resolvedScheme, toggleColorScheme } = useColorScheme();
  const isDark = resolvedScheme === "dark";
  const label = isDark ? "切换到浅色模式" : "切换到深色模式";

  return (
    <button
      type="button"
      className={className}
      data-testid="theme-toggle-btn"
      onClick={toggleColorScheme}
      title={label}
      aria-label={label}
    >
      {isDark ? <Sun size={iconSize} aria-hidden="true" /> : <Moon size={iconSize} aria-hidden="true" />}
    </button>
  );
}
