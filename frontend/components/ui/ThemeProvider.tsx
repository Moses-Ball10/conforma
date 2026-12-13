"use client";

import { Moon, Sun } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { cx } from "@/lib/format";

export type Theme = "dark" | "light";
export const THEME_STORAGE_KEY = "conforma.theme";

interface ThemeCtx {
  theme: Theme;
  setTheme: (t: Theme) => void;
  toggleTheme: () => void;
}

const Ctx = createContext<ThemeCtx>({
  theme: "dark",
  setTheme: () => {},
  toggleTheme: () => {},
});

export const useTheme = () => useContext(Ctx);

function applyDomTheme(t: Theme) {
  if (typeof document === "undefined") return;
  if (t === "light") {
    document.documentElement.dataset.theme = "light";
  } else {
    delete document.documentElement.dataset.theme;
  }
}

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<Theme>("dark");

  useEffect(() => {
    const param = new URLSearchParams(window.location.search).get("theme");
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    const initial: Theme =
      param === "light" || param === "dark" ? param : saved === "light" ? "light" : "dark";
    setThemeState(initial);
    applyDomTheme(initial);
  }, []);

  const setTheme = useCallback((next: Theme) => {
    setThemeState(next);
    applyDomTheme(next);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      /* ignore storage errors */
    }
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme(theme === "dark" ? "light" : "dark");
  }, [theme, setTheme]);

  return <Ctx.Provider value={{ theme, setTheme, toggleTheme }}>{children}</Ctx.Provider>;
}

/**
 * Minimalist topbar theme switch matching the enterprise button & pill language.
 */
export function ThemeToggle({ className, compact }: { className?: string; compact?: boolean }) {
  const { theme, toggleTheme } = useTheme();
  const isLight = theme === "light";

  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={isLight ? "Switch to dark mode" : "Switch to white mode"}
      title={isLight ? "Switch to dark mode" : "Switch to white mode"}
      className={cx(
        "inline-flex items-center gap-1.5 rounded-[3px] border border-cf-topbar-ctrl-border bg-cf-topbar-ctrl text-[12.5px] font-medium text-cf-topbar-text transition-colors hover:bg-cf-topbar-hover",
        compact ? "h-[30px] px-2.5" : "h-[30px] px-3",
        className,
      )}
    >
      {isLight ? (
        <Moon className="size-3.5 text-[#a5d0fb]" />
      ) : (
        <Sun className="size-3.5 text-[#f0b643]" />
      )}
      {!compact && <span>{isLight ? "Dark" : "Light"}</span>}
    </button>
  );
}
