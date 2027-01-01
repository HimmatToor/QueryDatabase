import { useCallback, useState } from "react";

export type Theme = "dark" | "light";

export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(
    () => (document.documentElement.dataset.theme as Theme | undefined) ?? "dark",
  );
  const toggle = useCallback(() => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("qd-theme", next);
    } catch {
      // storage can be unavailable (private windows); the choice then lasts this visit
    }
    setTheme(next);
  }, [theme]);
  return [theme, toggle];
}
