/**
 * Eventos globales para comunicar features sin importarlas entre sí.
 */

export const TAB_EVENT = "vd:select-tab";
export const REPEAT_DOWNLOAD_EVENT = "vd:repeat-download";

export function requestTab(name) {
  document.dispatchEvent(new CustomEvent(TAB_EVENT, { detail: name }));
}

export function requestRepeatDownload(entry) {
  document.dispatchEvent(new CustomEvent(REPEAT_DOWNLOAD_EVENT, { detail: entry }));
}
