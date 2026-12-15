/**
 * Punto de entrada de la interfaz.
 *
 * Importa los módulos, conecta los listeners y lanza la carga inicial.
 */

import { api } from "./api.js";
import { initTabs, selectTab } from "./app/tabs.js";
import {
  applyConvertPreset,
  browse,
  collectConvertSettings,
  commitConvertTags,
  loadConvertPreview,
  renderConvertTagChips,
  scheduleConvertPreview,
  submitConvert,
  syncBatchMode,
  updateConvertFields,
} from "./converter.js";
import {
  applyDownloadPreset,
  collectDownloadSettings,
  commitTagsInput,
  deleteSelectedPreset,
  handleDownloadAdvancedToggle,
  handleUrlChange,
  initDownloadEvents,
  loadConfig,
  loadPresets,
  pasteUrlFromClipboard,
  probe,
  renderDownloadTagChips,
  savePreset,
  selectAllSubtitles,
  submitDownload,
  toggleTagsSection,
  updateDownloadAdvancedSummary,
  updateProbeSize,
} from "./downloads.js";
import {
  bulkTagHistory,
  clearConversions,
  clearDownloadHistory,
  clearHistoryFilters,
  exportDownloadHistory,
  loadConversions,
  loadDownloadHistory,
  loadFacets,
  renderDownloadHistory,
  scheduleConversionsSearch,
  scheduleHistorySearch,
} from "./history.js";
import {
  cancelJob,
  clearFinishedJobs,
  refreshJobs,
  resumeInterruptedJobs,
} from "./jobs.js";
import {
  loadSchedules,
  openScheduleDialog,
  saveSchedule,
  scheduleRecurrenceFields,
} from "./schedules.js";
import { THEME_KEY, state } from "./state.js";
import {
  $,
  applyTheme,
  closeDialog,
  currentTheme,
  loadNotificationPrefs,
  setBusy,
  toast,
  toggleNotificationSound,
  toggleNotifications,
  toggleTheme,
} from "./ui.js";
import { formatBytes } from "./utils.js";

async function checkYtdlp(force = false, announce = true) {
  const status = $("update-status");
  status.textContent = "Consultando la última versión de yt-dlp…";
  try {
    const suffix = force ? "?force=true" : "";
    const data = await api(`/api/update-check${suffix}`);
    const installed = data.installed || "desconocida";
    if (data.update_available) {
      status.textContent =
        `Hay una versión nueva de yt-dlp: ${installed} → ${data.latest}. ` +
        "Actualiza con pip install -U yt-dlp.";
      if (announce) {
        toast(`Nueva versión de yt-dlp disponible: ${data.latest}.`, "warning");
      }
    } else if (data.latest) {
      status.textContent = `yt-dlp está actualizado (${installed}).`;
    } else if (data.error) {
      status.textContent =
        `No se pudo consultar PyPI (instalada ${installed}). Revisa la conexión.`;
    } else {
      status.textContent = `Versión instalada de yt-dlp: ${installed}.`;
    }
    return data;
  } catch (error) {
    status.textContent = `No se pudo comprobar la actualización: ${error.message}`;
    return null;
  }
}

async function runCheck() {
  setBusy($("check-button"), true, "Comprobando…");
  try {
    const data = await api("/api/check");
    const output = $("check-output");
    output.textContent = data.text || "(sin salida)";
    output.hidden = false;
  } catch (error) {
    toast(error.message);
  } finally {
    setBusy($("check-button"), false, "Ejecutar diagnóstico");
  }
}

async function cleanCache(dryRun) {
  if (
    !dryRun &&
    !window.confirm(
      "¿Eliminar la caché HLS y los restos temporales de la carpeta de descargas? " +
        "No se borran los archivos finales."
    )
  ) {
    return;
  }
  const status = $("clean-status");
  status.textContent = dryRun ? "Calculando…" : "Limpiando…";
  try {
    const data = await api("/api/clean", {
      method: "POST",
      body: { older_than: $("clean-age").value, dry_run: dryRun },
    });
    const candidates = Array.isArray(data.candidates) ? data.candidates.length : 0;
    const bytes = dryRun ? data.candidate_bytes : data.deleted_bytes;
    if (candidates === 0) {
      status.textContent = "No hay caché ni restos que limpiar.";
    } else if (dryRun) {
      status.textContent =
        `Se eliminarían ${candidates} elemento(s) y se liberarían ${formatBytes(bytes)}.`;
    } else {
      status.textContent =
        `Se eliminaron ${data.deleted} de ${candidates} elemento(s); ` +
        `${formatBytes(bytes)} liberados.`;
    }
    const errors = Array.isArray(data.errors) ? data.errors.length : 0;
    if (errors > 0) {
      status.textContent += ` ${errors} aviso(s); revisa el registro.`;
    }
    toast(dryRun ? "Simulación completada." : "Limpieza completada.", "success");
  } catch (error) {
    status.textContent = "";
    toast(error.message);
  }
}

function init() {
  if (window.location.search.includes("token=")) {
    window.history.replaceState({}, "", window.location.pathname + window.location.hash);
  }

  initTabs();
  selectTab("download");
  initDownloadEvents();

  applyTheme(currentTheme(), false);
  $("theme-toggle").addEventListener("click", toggleTheme);
  loadNotificationPrefs();
  $("notify-jobs").addEventListener("change", toggleNotifications);
  $("notify-sound").addEventListener("change", toggleNotificationSound);
  if (typeof window.matchMedia === "function") {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const syncSystemTheme = (event) => {
      let saved = null;
      try {
        saved = localStorage.getItem(THEME_KEY);
      } catch {
        saved = null;
      }
      if (!saved) applyTheme(event.matches ? "dark" : "light", false);
    };
    if (typeof media.addEventListener === "function") {
      media.addEventListener("change", syncSystemTheme);
    }
  }

  $("tags-toggle").addEventListener("click", () => toggleTagsSection());
  $("tags-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === ",") {
      event.preventDefault();
      commitTagsInput();
    } else if (
      event.key === "Backspace" &&
      !$("tags-input").value &&
      state.downloadTags.length > 0
    ) {
      state.downloadTags.pop();
      renderDownloadTagChips();
    }
  });
  $("tags-input").addEventListener("input", (event) => {
    if (event.target.value.includes(",")) commitTagsInput();
  });
  $("tags-input").addEventListener("blur", commitTagsInput);

  $("history-search").addEventListener("input", scheduleHistorySearch);
  $("history-date-from").addEventListener("change", () => {
    state.history.dateFrom = $("history-date-from").value;
    loadDownloadHistory();
  });
  $("history-date-to").addEventListener("change", () => {
    state.history.dateTo = $("history-date-to").value;
    loadDownloadHistory();
  });
  $("history-min-size").addEventListener("change", () => {
    state.history.minSize = $("history-min-size").value;
    loadDownloadHistory();
  });
  $("history-max-size").addEventListener("change", () => {
    state.history.maxSize = $("history-max-size").value;
    loadDownloadHistory();
  });
  $("history-min-rating").addEventListener("change", () => {
    state.history.minRating = $("history-min-rating").value;
    loadDownloadHistory();
  });
  $("history-export-csv").addEventListener("click", () => exportDownloadHistory("csv"));
  $("history-export-json").addEventListener("click", () => exportDownloadHistory("json"));
  $("history-sort").addEventListener("change", () => {
    state.history.sort = $("history-sort").value;
    loadDownloadHistory();
  });
  $("history-genre-filter").addEventListener("change", () => {
    state.history.genre = $("history-genre-filter").value;
    loadDownloadHistory();
  });
  $("history-tag-mode").addEventListener("change", () => {
    state.history.tagMode = $("history-tag-mode").value;
    loadDownloadHistory();
  });
  $("history-clear-filters").addEventListener("click", clearHistoryFilters);
  $("history-select-all").addEventListener("change", (event) => {
    if (event.target.checked) {
      for (const entry of state.history.downloads) {
        state.history.selected.add(entry.id);
      }
    } else {
      state.history.selected.clear();
    }
    renderDownloadHistory();
  });
  $("history-bulk-add").addEventListener("click", () => bulkTagHistory("add"));
  $("history-bulk-remove").addEventListener("click", () => bulkTagHistory("remove"));
  $("history-bulk-tags").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      bulkTagHistory("add");
    }
  });
  $("history-selection-clear").addEventListener("click", () => {
    state.history.selected.clear();
    renderDownloadHistory();
  });

  $("download-preset").addEventListener("change", () => {
    if ($("download-preset").value) applyDownloadPreset();
  });
  $("download-preset-apply").addEventListener("click", applyDownloadPreset);
  $("download-preset-save").addEventListener("click", () =>
    savePreset("download", collectDownloadSettings())
  );
  $("download-preset-delete").addEventListener("click", () =>
    deleteSelectedPreset("download")
  );
  $("convert-preset").addEventListener("change", () => {
    if ($("convert-preset").value) applyConvertPreset();
  });
  $("convert-preset-apply").addEventListener("click", applyConvertPreset);
  $("convert-preset-save").addEventListener("click", () =>
    savePreset("convert", collectConvertSettings())
  );
  $("convert-preset-delete").addEventListener("click", () =>
    deleteSelectedPreset("convert")
  );
  $("convert-batch").addEventListener("change", syncBatchMode);
  $("browse-files").addEventListener("click", () => browse("files", "convert-paths"));
  $("quality").addEventListener("change", updateProbeSize);
  $("subtitles-select-all").addEventListener("click", () => selectAllSubtitles(true));
  $("subtitles-select-none").addEventListener("click", () => selectAllSubtitles(false));
  $("jobs-clear-finished").addEventListener("click", clearFinishedJobs);
  $("jobs-resume").addEventListener("click", resumeInterruptedJobs);
  $("clean-preview").addEventListener("click", () => cleanCache(true));
  $("clean-run").addEventListener("click", () => cleanCache(false));
  $("update-check-button").addEventListener("click", () => checkYtdlp(true, true));

  $("conversions-search").addEventListener("input", scheduleConversionsSearch);
  $("conversions-refresh").addEventListener("click", loadConversions);
  $("conversions-clear").addEventListener("click", clearConversions);
  window.addEventListener("beforeunload", (event) => {
    if (!state.hasActiveJobs) return;
    event.preventDefault();
    event.returnValue = "";
  });

  $("paste-url").addEventListener("click", pasteUrlFromClipboard);
  $("probe-again").addEventListener("click", () => probe({ force: true }));
  $("url").addEventListener("input", handleUrlChange);
  $("download-advanced").addEventListener("toggle", handleDownloadAdvancedToggle);
  $("download-form").addEventListener("input", updateDownloadAdvancedSummary);
  $("download-form").addEventListener("change", updateDownloadAdvancedSummary);
  $("url").addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    const details = $("download-advanced");
    if (details && !details.open) details.open = true;
    else probe({ force: true });
  });
  $("download-form").addEventListener("submit", submitDownload);
  $("convert-form").addEventListener("submit", submitConvert);
  $("schedule-download-button").addEventListener("click", () =>
    openScheduleDialog("download")
  );
  $("schedule-convert-button").addEventListener("click", () =>
    openScheduleDialog("convert")
  );
  $("schedule-recurrence").addEventListener("change", scheduleRecurrenceFields);
  $("schedule-cancel").addEventListener("click", () => {
    closeDialog($("schedule-dialog"));
    state.scheduleDraft = null;
  });
  $("schedule-form").addEventListener("submit", saveSchedule);
  $("schedule-runs-close").addEventListener("click", () => {
    closeDialog($("schedule-runs-dialog"));
  });
  $("schedules-refresh").addEventListener("click", loadSchedules);
  $("convert-action").addEventListener("change", updateConvertFields);
  $("convert-path").addEventListener("input", scheduleConvertPreview);
  $("convert-path").addEventListener("change", scheduleConvertPreview);
  $("convert-value").addEventListener("change", scheduleConvertPreview);
  $("trim-start").addEventListener("input", scheduleConvertPreview);
  $("trim-end").addEventListener("input", scheduleConvertPreview);
  $("convert-preview-refresh").addEventListener("click", loadConvertPreview);
  $("convert-tags-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === ",") {
      event.preventDefault();
      commitConvertTags();
    } else if (
      event.key === "Backspace" &&
      !$("convert-tags-input").value &&
      state.convert.tags.length > 0
    ) {
      state.convert.tags.pop();
      renderConvertTagChips();
    }
  });
  $("convert-tags-input").addEventListener("input", (event) => {
    if (event.target.value.includes(",")) commitConvertTags();
  });
  $("convert-tags-input").addEventListener("blur", commitConvertTags);
  $("check-button").addEventListener("click", runCheck);
  $("browse-output").addEventListener("click", () => browse("folder", "output"));
  $("browse-file").addEventListener("click", () => browse("file", "convert-path"));
  $("browse-convert-output").addEventListener("click", () =>
    browse("folder", "convert-output")
  );
  $("download-cancel").addEventListener("click", () => cancelJob("download"));
  $("convert-cancel").addEventListener("click", () => cancelJob("convert"));
  $("refresh-history").addEventListener("click", refreshJobs);
  $("download-history-refresh").addEventListener("click", loadDownloadHistory);
  $("download-history-clear").addEventListener("click", clearDownloadHistory);
  $("history-close").addEventListener("click", () => {
    closeDialog($("history-dialog"));
  });

  updateConvertFields();
  renderDownloadTagChips();
  renderConvertTagChips();
  loadConfig();
  loadPresets();
  loadFacets();
  refreshJobs();
  checkYtdlp(false, true);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}
