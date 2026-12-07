/**
 * Navegación entre pestañas: activa el panel y dispara la carga de su feature.
 *
 * Vive en `app/` para que las features no se importen entre sí solo para
 * cambiar de pestaña; estas publican `requestTab()` y este módulo decide qué
 * datos cargar.
 */

import { loadConversions, loadDownloadHistory } from "../history.js";
import { loadSchedules } from "../schedules.js";
import { TAB_EVENT } from "../ui.js";

const TAB_LOADERS = {
  history: [loadDownloadHistory, loadConversions],
  schedules: [loadSchedules],
};

export function selectTab(name) {
  document.querySelectorAll(".tab").forEach((button) => {
    const active = button.dataset.panel === name;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".panel").forEach((panel) => {
    panel.hidden = panel.id !== `panel-${name}`;
  });
  for (const load of TAB_LOADERS[name] || []) load();
}

export function initTabs() {
  document.addEventListener(TAB_EVENT, (event) => selectTab(event.detail));
  document.querySelectorAll(".tab").forEach((button) => {
    button.addEventListener("click", () => selectTab(button.dataset.panel));
  });
}
