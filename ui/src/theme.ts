// Light or dark. This choice is the only thing the page ever saves in the browser.

const NAME = "theme";

export function applySavedTheme(): void {
  try {
    const saved = localStorage.getItem(NAME);
    if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
  } catch {
    // A browser can forbid saving. Then the page follows the computer's setting.
  }
}

export function isDark(): boolean {
  const chosen = document.documentElement.dataset.theme;
  return chosen ? chosen === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
}

export function chooseTheme(name: "light" | "dark"): void {
  document.documentElement.dataset.theme = name;
  try {
    localStorage.setItem(NAME, name);
  } catch {
    // Not saved: it lasts until the page is refreshed.
  }
}
