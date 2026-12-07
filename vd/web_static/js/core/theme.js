/**
 * Tema claro/oscuro y su persistencia.
 */

import { THEME_KEY } from "../state.js";
import { $ } from "./dom.js";

export function currentTheme() {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

export function applyTheme(theme, persist = true) {
  const next = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  if (persist) {
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch {
      // Sin almacenamiento disponible: el tema solo dura esta visita.
    }
  }
  const button = $("theme-toggle");
  if (button) {
    const label = next === "dark" ? "Activar modo claro" : "Activar modo oscuro";
    button.setAttribute("aria-label", label);
    button.title = label;
  }
}

export function toggleTheme() {
  applyTheme(currentTheme() === "dark" ? "light" : "dark");
}
