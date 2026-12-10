"use client";

import { useEffect, useState } from "react";

type Theme = "system" | "light" | "dark";
const NEXT: Record<Theme, Theme> = { system: "light", light: "dark", dark: "system" };
const LABEL: Record<Theme, string> = {
  system: "Theme: match device",
  light: "Theme: light",
  dark: "Theme: dark",
};

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>("system");

  useEffect(() => {
    const saved = window.localStorage.getItem("sb.theme");
    // Reading a browser-only setting after mount; the server always renders "system".
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (saved === "light" || saved === "dark") setTheme(saved);
  }, []);

  const cycle = () => {
    const next = NEXT[theme];
    setTheme(next);
    if (next === "system") {
      window.localStorage.removeItem("sb.theme");
      delete document.documentElement.dataset.theme;
    } else {
      window.localStorage.setItem("sb.theme", next);
      document.documentElement.dataset.theme = next;
    }
  };

  return (
    <button type="button" className="btn btn-secondary text-sm" onClick={cycle}>
      {LABEL[theme]}
    </button>
  );
}
