/**
 * Formulario de descarga: recogida y aplicación de opciones, repetición de
 * entradas, configuración, portapapeles y envío del trabajo.
 */

import { api } from "../api.js";
import { requestTab } from "../core/events.js";
import { refreshJobs, showDuplicate, startJobCard } from "../jobs.js";
import { state } from "../state.js";
import { $, setBusy, toast } from "../ui.js";
import { extractUrl, formatDate, formatScheduled, uniqueTags } from "../utils.js";
import {
  commitTagsInput,
  renderDownloadTagChips,
  toggleTagsSection,
} from "./download_tags.js";
import {
  SUBTITLE_FORMATS,
  clearProbeFeedback,
  clearProbeResults,
  playlistSelection,
  probeAdvancedOnOpen,
  selectedSubtitleTracks,
  subtitleTracksFromSettings,
  syncSubtitleSelection,
  updateProbeButtons,
  updateSubtitleControls,
  updateProbeSize,
} from "./download_probe.js";

export function ensureServerOption(value) {
  const server = $("server");
  if (!value) return;
  if (server.tagName !== "SELECT") {
    if (!server.value) server.value = value;
    return;
  }
  if ([...server.options].some((option) => option.value === value)) return;
  const option = document.createElement("option");
  option.value = value;
  option.textContent = value;
  server.append(option);
}

export function collectDownloadForm() {
  const qualityValue = $("quality").value || state.probe.pendingQuality;
  const subtitles = selectedSubtitleTracks();
  const hasSubtitles = subtitles.length > 0;
  const subtitleFormat =
    hasSubtitles && SUBTITLE_FORMATS.has($("subtitle-format").value)
      ? $("subtitle-format").value
      : "best";
  const embedSubtitles = hasSubtitles && $("embed-subtitles").checked;
  return {
    url: $("url").value.trim(),
    audio: $("audio").checked,
    quality: qualityValue ? Number(qualityValue) : null,
    subtitles,
    subtitle_format: subtitleFormat,
    embed_subtitles: embedSubtitles,
    subtitle: hasSubtitles ? subtitles[0].language : null,
    automatic_subtitle: hasSubtitles ? Boolean(subtitles[0].automatic) : false,
    cookies: $("cookies").value || null,
    server: $("server").value || null,
    output: $("output").value.trim() || null,
    tags: [...state.downloadTags],
    genre: $("genre-input").value.trim() || null,
    embed_tags: $("embed-tags").checked,
    only_new: $("only-new").checked,
  };
}

export function collectDownloadSettings() {
  const { url: _url, ...settings } = collectDownloadForm();
  return settings;
}

let suppressUrlReset = false;
let suppressAdvancedProbe = false;

function defaultOutputFolder() {
  return state.config && state.config.downloads ? String(state.config.downloads) : "";
}

function hasCustomOutput() {
  const value = $("output").value.trim();
  return Boolean(value) && value !== defaultOutputFolder().trim();
}

export function hasNonDefaultDownloadOptions() {
  return Boolean(
    $("audio").checked ||
      $("only-new").checked ||
      $("cookies").value ||
      $("server").value.trim() ||
      $("schedule-at").value ||
      $("genre-input").value.trim() ||
      $("embed-tags").checked ||
      state.downloadTags.length > 0 ||
      hasCustomOutput() ||
      !$("probe-result").hidden ||
      $("quality").value ||
      state.probe.pendingQuality ||
      state.probe.pendingSubtitles.length > 0
  );
}

export function updateDownloadAdvancedSummary() {
  const summary = $("download-advanced-summary");
  if (!summary) return;
  const items = [];
  if ($("audio").checked) items.push("Solo audio");
  if ($("only-new").checked) items.push("Solo nuevos");
  if (state.downloadTags.length > 0) {
    items.push(
      state.downloadTags.length === 1 ? "1 etiqueta" : `${state.downloadTags.length} etiquetas`
    );
  }
  if ($("genre-input").value.trim()) items.push("Género");
  if ($("embed-tags").checked) items.push("Metadatos incrustados");
  if ($("cookies").value) items.push("Cookies");
  if ($("server").value.trim()) items.push("Servidor");
  if (hasCustomOutput()) items.push("Carpeta personalizada");
  if ($("schedule-at").value) items.push("Programada");
  if ($("quality").value) items.push(`Calidad ${$("quality").value}p`);
  const subtitles = selectedSubtitleTracks();
  if (subtitles.length > 0) items.push(`${subtitles.length} subtítulo(s)`);
  if (!$("probe-result").hidden && items.length === 0) items.push("Análisis activo");
  summary.textContent = items.join(" · ");
  summary.hidden = items.length === 0;
}

export function openDownloadAdvanced() {
  const details = $("download-advanced");
  if (!details) return;
  if (!details.open) {
    suppressAdvancedProbe = true;
    details.open = true;
  }
  updateDownloadAdvancedSummary();
}

export function handleDownloadAdvancedToggle() {
  updateDownloadAdvancedSummary();
  const details = $("download-advanced");
  if (!details || !details.open) return;
  if (suppressAdvancedProbe) {
    suppressAdvancedProbe = false;
    return;
  }
  probeAdvancedOnOpen();
}

export function setDownloadUrl(url) {
  const value = String(url || "");
  const changed = value.trim() !== $("url").value.trim();
  suppressUrlReset = true;
  try {
    $("url").value = value;
  } finally {
    suppressUrlReset = false;
  }
  if (changed) clearProbeResults();
  state.downloadUrlForOptions = value.trim();
  updateProbeButtons();
}

function resetDownloadOptions() {
  $("audio").checked = false;
  $("only-new").checked = false;
  $("cookies").value = "";
  $("server").value = "";
  $("output").value = defaultOutputFolder();
  $("schedule-at").value = "";
  $("download-preset").value = "";
  $("tags-input").value = "";
  state.downloadTags = [];
  renderDownloadTagChips();
  toggleTagsSection(false);
  $("genre-input").value = "";
  $("embed-tags").checked = false;

  state.subtitles.clear();
  state.probe.title = "";
  state.probe.size = null;
  state.probe.formats.clear();
  state.probe.playlist = null;
  state.probe.selectedItems.clear();
  state.probe.pendingQuality = "";
  state.probe.pendingSubtitles = [];
  $("probe-result").hidden = true;
  $("playlist-box").hidden = true;
  $("probe-title").textContent = "";
  $("probe-meta").textContent = "";
  $("quality").textContent = "";
  $("subtitle-tracks-container").textContent = "";
  $("subtitle-format").value = "best";
  $("embed-subtitles").checked = false;
  updateSubtitleControls();
  clearProbeFeedback();

  const details = $("download-advanced");
  if (details) details.open = false;
  updateDownloadAdvancedSummary();
}

export function handleUrlChange() {
  if (suppressUrlReset) return;
  const url = $("url").value.trim();
  if (url === state.downloadUrlForOptions) return;
  const hadUrl = Boolean(state.downloadUrlForOptions);
  if (hadUrl && hasNonDefaultDownloadOptions()) {
    resetDownloadOptions();
    toast("Opciones de la descarga anterior restablecidas.", "success");
  }
  state.downloadUrlForOptions = url;
  updateDownloadAdvancedSummary();
  updateProbeButtons();
}

export function applyDownloadSettingsToForm(settings) {
  $("audio").checked = Boolean(settings.audio);
  $("cookies").value = settings.cookies || "";
  ensureServerOption(settings.server);
  $("server").value = settings.server || "";
  if (settings.output) $("output").value = settings.output;
  state.downloadTags = uniqueTags(settings.tags || []);
  renderDownloadTagChips();
  $("genre-input").value = settings.genre || "";
  $("embed-tags").checked = Boolean(settings.embed_tags);
  $("only-new").checked = Boolean(settings.only_new);
  state.probe.pendingQuality = settings.quality ? String(settings.quality) : "";
  const quality = $("quality");
  if (
    state.probe.pendingQuality &&
    [...quality.options].some((option) => option.value === state.probe.pendingQuality)
  ) {
    quality.value = state.probe.pendingQuality;
  }
  const tracks = subtitleTracksFromSettings(settings);
  state.probe.pendingSubtitles = tracks;
  $("subtitle-format").value = SUBTITLE_FORMATS.has(settings.subtitle_format)
    ? settings.subtitle_format
    : "best";
  $("embed-subtitles").checked = Boolean(settings.embed_subtitles);
  if (syncSubtitleSelection(tracks)) state.probe.pendingSubtitles = [];
  if (state.downloadTags.length > 0 || settings.genre) toggleTagsSection(true);
  updateProbeSize();
  updateDownloadAdvancedSummary();
  if (hasNonDefaultDownloadOptions()) openDownloadAdvanced();
}

export function repeatDownload(entry) {
  const url = String(entry.source_url || "").trim();
  if (!url) {
    toast("Esta entrada no tiene URL de origen.");
    return;
  }
  setDownloadUrl(url);
  $("audio").checked = entry.kind === "audio";
  $("embed-tags").checked = Boolean(entry.embed_tags);
  if (entry.path) {
    const folder = String(entry.path).replace(/[\\/][^\\/]+$/, "");
    if (folder) $("output").value = folder;
  }
  state.downloadTags = uniqueTags(entry.tags || []);
  renderDownloadTagChips();
  $("genre-input").value = entry.genre || "";
  if (state.downloadTags.length > 0 || entry.genre) toggleTagsSection(true);
  $("probe-result").hidden = true;
  $("playlist-box").hidden = true;
  $("quality").textContent = "";
  $("subtitle-tracks-container").textContent = "";
  $("subtitle-format").value = "best";
  $("embed-subtitles").checked = false;
  state.subtitles.clear();
  state.probe.title = "";
  state.probe.size = null;
  state.probe.formats.clear();
  state.probe.playlist = null;
  state.probe.selectedItems.clear();
  state.probe.pendingQuality = entry.height ? String(entry.height) : "";
  state.probe.pendingSubtitles = subtitleTracksFromSettings(entry);
  clearProbeFeedback();
  updateSubtitleControls();
  ensureServerOption(entry.server);
  $("server").value = entry.server || "";
  openDownloadAdvanced();
  requestTab("download");
  $("url").focus();
  toast("Datos cargados. Revisa las opciones y pulsa Descargar.", "success");
}

export async function confirmDownloadExists(url) {
  try {
    const params = new URLSearchParams({ url });
    if (state.probe.title) params.set("title", state.probe.title);
    if (state.probe.size) params.set("size_bytes", String(state.probe.size));
    const data = await api(`/api/history/lookup?${params.toString()}`);
    const entry = data && data.download;
    if (!entry) return true;
    const when = entry.created_at ? ` el ${formatDate(entry.created_at)}` : "";
    const title = entry.title ? `«${entry.title}»` : "esta URL";
    const reason =
      data.reason === "title_size" ? " (mismo título y un tamaño muy parecido)" : "";
    return window.confirm(
      `Ya descargaste ${title}${when}${reason}.\n\n¿Quieres descargarla otra vez?`
    );
  } catch {
    // Si la consulta falla, no impedimos una descarga legítima.
    return true;
  }
}

export async function loadConfig() {
  try {
    const config = await api("/api/config");
    state.config = config;
    $("version").textContent = `v${config.version}`;
    if (!$("output").value) {
      $("output").value = config.downloads || "";
    }
    const select = $("cookies");
    select.textContent = "";
    const auto = document.createElement("option");
    auto.value = "";
    auto.textContent = "Automático (según la URL)";
    select.append(auto);
    const none = document.createElement("option");
    none.value = "none";
    none.textContent = "Sin cookies";
    select.append(none);
    for (const choice of config.cookies || []) {
      const option = document.createElement("option");
      option.value = choice.value;
      option.textContent = choice.exists ? choice.label : `${choice.label} (sin archivo)`;
      option.disabled = !choice.exists;
      select.append(option);
    }
  } catch (error) {
    toast(`No se pudo cargar la configuración: ${error.message}`);
  }
}

export async function pasteUrlFromClipboard() {
  if (!navigator.clipboard || typeof navigator.clipboard.readText !== "function") {
    toast("Este navegador no permite leer el portapapeles. Pega con Ctrl+V.");
    return;
  }
  try {
    const url = extractUrl(await navigator.clipboard.readText());
    if (!url) {
      toast("El portapapeles no contiene una URL válida.");
      return;
    }
    $("url").value = url;
    handleUrlChange();
    $("url").focus();
    toast("URL pegada desde el portapapeles.", "success");
  } catch (error) {
    toast(`No se pudo leer el portapapeles: ${error.message}. Pega con Ctrl+V.`);
  }
}

function setDownloadBusy(busy) {
  const label = busy ? "Iniciando…" : "Descargar";
  for (const id of ["download-button", "download-button-top"]) {
    const button = $(id);
    if (button) setBusy(button, busy, label);
  }
}

export async function submitDownload(event) {
  event.preventDefault();
  const url = $("url").value.trim();
  if (!url) {
    toast("Escribe una URL.");
    return;
  }
  commitTagsInput();
  if (!(await confirmDownloadExists(url))) return;
  const playlist = playlistSelection();
  if (!playlist) return;
  const body = {
    ...collectDownloadForm(),
    playlist: playlist.playlist,
    playlist_items: playlist.playlist_items,
  };
  const scheduleValue = $("schedule-at").value;
  if (scheduleValue) body.scheduled_at = scheduleValue;
  setDownloadBusy(true);
  try {
    const job = await api("/api/download", { method: "POST", body });
    state.tracked.download = job.id;
    state.probe.pendingQuality = "";
    state.probe.pendingSubtitles = [];
    startJobCard("download");
    if (scheduleValue) {
      $("schedule-at").value = "";
      updateDownloadAdvancedSummary();
      const when = formatScheduled(job.scheduled_at);
      toast(when ? `Descarga programada para ${when}.` : "Descarga programada.", "success");
    }
    await refreshJobs();
  } catch (error) {
    if (error.status === 409 && error.jobId) {
      showDuplicate(error, "download");
    } else {
      toast(error.message, error.status === 409 ? "warning" : "error");
    }
  } finally {
    setDownloadBusy(false);
  }
}
