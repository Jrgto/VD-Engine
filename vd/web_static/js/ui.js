/**
 * Fachada de utilidades de interfaz.
 *
 * Mantiene una API estable para las features y delega en módulos pequeños de
 * `core/`: primitivas del DOM, eventos, avisos, diálogos, tema y
 * notificaciones. No conoce ninguna feature ni carga sus datos.
 */

export { $, fillDatalist, previewRow, setBusy } from "./core/dom.js";
export { REPEAT_DOWNLOAD_EVENT, TAB_EVENT, requestRepeatDownload, requestTab } from "./core/events.js";
export { toast } from "./core/toasts.js";
export { closeDialog, openDialog } from "./core/modals.js";
export { applyTheme, currentTheme, toggleTheme } from "./core/theme.js";
export {
  loadNotificationPrefs,
  playNotificationSound,
  toggleNotificationSound,
  toggleNotifications,
  trackFinishedJobs,
  updateTitleBadge,
} from "./core/notifications.js";
