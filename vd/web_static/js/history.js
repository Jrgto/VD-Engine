/**
 * Punto de entrada del historial.
 *
 * Mantiene la API pública histórica y delega en las features de descargas y
 * conversiones, que no se importan entre sí.
 */

export {
  applyFacets,
  bulkTagHistory,
  clearDownloadHistory,
  clearHistoryFilters,
  deleteHistoryEntry,
  embedHistoryEntry,
  exportDownloadHistory,
  historyHasFilters,
  historyParams,
  loadDownloadHistory,
  loadFacets,
  openHistoryEntry,
  renderHistoryFacets,
  saveHistoryEdit,
  scheduleHistorySearch,
  toggleHistoryTag,
} from "./features/history_downloads.js";

export {
  configureHistoryItems,
  createHistoryItem,
  historySubtitleTracks,
  renderBulkBar,
  renderDownloadHistory,
  renderHistoryMessage,
  syncSelectAll,
} from "./features/history_download_items.js";

export {
  clearConversions,
  conversionActionLabel,
  createConversionItem,
  deleteConversion,
  loadConversions,
  openConversionEntry,
  renderConversions,
  scheduleConversionsSearch,
} from "./features/history_conversions.js";
