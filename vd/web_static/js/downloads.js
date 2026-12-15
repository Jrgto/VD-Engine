/**
 * Orquestador de descargas.
 *
 * Conecta el formulario, el análisis de URL y los presets, y mantiene la API
 * pública que consumen el resto de módulos y `main.js`.
 */

import { REPEAT_DOWNLOAD_EVENT } from "./core/events.js";
import { toast } from "./ui.js";
import {
  applyDownloadSettingsToForm,
  collectDownloadForm,
  collectDownloadSettings,
  confirmDownloadExists,
  ensureServerOption,
  handleDownloadAdvancedToggle,
  handleUrlChange,
  loadConfig,
  openDownloadAdvanced,
  pasteUrlFromClipboard,
  repeatDownload,
  setDownloadUrl,
  submitDownload,
  updateDownloadAdvancedSummary,
} from "./features/download_form.js";
import {
  deleteSelectedPreset,
  loadPresets,
  renderPresets,
  savePreset,
  selectedPreset,
} from "./features/download_presets.js";
import {
  playlistSelection,
  probe,
  selectAllSubtitles,
  updateProbeSize,
} from "./features/download_probe.js";
import {
  commitTagsInput,
  renderDownloadTagChips,
  toggleTagsSection,
} from "./features/download_tags.js";

export {
  applyDownloadSettingsToForm,
  collectDownloadForm,
  collectDownloadSettings,
  commitTagsInput,
  confirmDownloadExists,
  deleteSelectedPreset,
  ensureServerOption,
  handleDownloadAdvancedToggle,
  handleUrlChange,
  loadConfig,
  loadPresets,
  openDownloadAdvanced,
  pasteUrlFromClipboard,
  playlistSelection,
  probe,
  renderDownloadTagChips,
  renderPresets,
  repeatDownload,
  savePreset,
  selectAllSubtitles,
  selectedPreset,
  setDownloadUrl,
  submitDownload,
  toggleTagsSection,
  updateDownloadAdvancedSummary,
  updateProbeSize,
};

export function applyDownloadPreset() {
  const preset = selectedPreset("download");
  if (!preset) {
    toast("Selecciona un preset de descarga.");
    return;
  }
  applyDownloadSettingsToForm(preset.settings || {});
  toast(`Preset «${preset.name}» aplicado.`, "success");
}

export function initDownloadEvents() {
  document.addEventListener(REPEAT_DOWNLOAD_EVENT, (event) => repeatDownload(event.detail));
}
