import { useCallback, useEffect, useState } from "react";

export type Theme = "dark" | "light";

/** localStorage key for an explicit theme choice. Without one the theme follows prefers-color-scheme. */
export const THEME_STORAGE_KEY = "panel-reader:theme";
const THEME_COLORS: Record<Theme, string> = { dark: "#0C0D12", light: "#F6F2EA" };

function storedTheme(): Theme | null {
  try {
    const value = window.localStorage.getItem(THEME_STORAGE_KEY);
    return value === "dark" || value === "light" ? value : null;
  } catch {
    return null;
  }
}

function systemTheme(): Theme {
  return window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", THEME_COLORS[theme]);
}

/** Applies the initial theme before the first render so the page does not flash the wrong palette. */
export function initTheme(): void {
  applyTheme(storedTheme() ?? systemTheme());
}

export function useTheme(): { theme: Theme; toggleTheme: () => void } {
  const [theme, setTheme] = useState<Theme>(() => storedTheme() ?? systemTheme());

  useEffect(() => applyTheme(theme), [theme]);

  useEffect(() => {
    // Follow live system changes until the reader makes an explicit choice.
    const query = window.matchMedia?.("(prefers-color-scheme: light)");
    if (!query) return;
    const follow = () => { if (!storedTheme()) setTheme(query.matches ? "light" : "dark"); };
    query.addEventListener("change", follow);
    return () => query.removeEventListener("change", follow);
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme((current) => {
      const next: Theme = current === "dark" ? "light" : "dark";
      try { window.localStorage.setItem(THEME_STORAGE_KEY, next); } catch { /* Theme still applies for this session. */ }
      return next;
    });
  }, []);

  return { theme, toggleTheme };
}
