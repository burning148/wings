import { useCallback, useEffect, useState } from "react";

export type ColorScheme = "light" | "dark";
export type ColorSchemeOverride = ColorScheme | null;

const COLOR_SCHEME_STORAGE_KEY = "color-scheme";

function getSystemScheme(): ColorScheme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return "light";
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function readStoredOverride(): ColorSchemeOverride {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    const raw = window.localStorage.getItem(COLOR_SCHEME_STORAGE_KEY);
    if (raw === "light" || raw === "dark") {
      return raw;
    }
  } catch {
    // 浏览器禁用本地存储时忽略读取错误，回退到跟随系统
  }
  return null;
}

function applyColorSchemeMeta(override: ColorSchemeOverride): void {
  if (typeof document === "undefined") {
    return;
  }
  const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
  if (meta) {
    meta.content = override ?? "light dark";
  }
}

/**
 * 页面浅色 / 暗黑配色方案管理 Hook。
 *
 * 采用两态智能切换模型：默认跟随系统配色（meta content="light dark"）；
 * 手动切换到与系统相反的配色时持久化显式覆盖，切回与系统一致时移除覆盖并恢复跟随系统。
 */
export function useColorScheme(): {
  resolvedScheme: ColorScheme;
  override: ColorSchemeOverride;
  toggleColorScheme: () => void;
} {
  const [systemScheme, setSystemScheme] = useState<ColorScheme>(getSystemScheme);
  const [override, setOverride] = useState<ColorSchemeOverride>(readStoredOverride);

  // 初始挂载时同步 meta，并监听系统配色与跨标签页 storage 变更
  useEffect(() => {
    applyColorSchemeMeta(override);
  }, [override]);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");
    const handleMediaChange = (event: MediaQueryListEvent) => {
      // 仅更新当前解析到的系统主题，不移除用户已保存的显式偏好
      setSystemScheme(event.matches ? "dark" : "light");
    };
    mediaQuery.addEventListener("change", handleMediaChange);
    return () => {
      mediaQuery.removeEventListener("change", handleMediaChange);
    };
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    const handleStorage = (event: StorageEvent) => {
      if (event.key !== COLOR_SCHEME_STORAGE_KEY && event.key !== null) {
        return;
      }
      const next =
        event.newValue === "light" || event.newValue === "dark" ? event.newValue : null;
      setOverride(next);
    };
    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener("storage", handleStorage);
    };
  }, []);

  const resolvedScheme: ColorScheme = override ?? systemScheme;

  const toggleColorScheme = useCallback(() => {
    const currentSystem = getSystemScheme();
    const currentResolved: ColorScheme = override ?? currentSystem;
    const target: ColorScheme = currentResolved === "dark" ? "light" : "dark";
    const nextOverride: ColorSchemeOverride = target === currentSystem ? null : target;

    try {
      if (nextOverride === null) {
        window.localStorage.removeItem(COLOR_SCHEME_STORAGE_KEY);
      } else {
        window.localStorage.setItem(COLOR_SCHEME_STORAGE_KEY, nextOverride);
      }
    } catch {
      // 即使无法写入 localStorage，仍保证当前页面主题即时生效
    }

    setOverride(nextOverride);
    applyColorSchemeMeta(nextOverride);
  }, [override]);

  return { resolvedScheme, override, toggleColorScheme };
}
