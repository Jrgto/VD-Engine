/**
 * Avisos efímeros de la interfaz.
 */

import { textSpan } from "../utils.js";
import { $ } from "./dom.js";

let toastTimer = null;

export function toast(message, kind = "error", action = null) {
  const element = $("toast");
  element.textContent = "";
  element.append(textSpan(message));
  if (action && action.label && typeof action.onClick === "function") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "link toast-action";
    button.textContent = action.label;
    button.addEventListener("click", () => {
      element.hidden = true;
      action.onClick();
    });
    element.append(button);
  }
  element.className = `toast ${kind}`;
  element.hidden = false;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    element.hidden = true;
  }, 7000);
}
