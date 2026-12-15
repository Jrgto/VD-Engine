/**
 * Análisis de URL, playlist, calidades y subtítulos del formulario de descarga.
 */

import { api } from "../api.js";
import { state } from "../state.js";
import { $, setBusy, toast } from "../ui.js";
import { formatBytes, formatDuration, textSpan } from "../utils.js";

export const SUBTITLE_FORMATS = new Set(["best", "vtt", "srt"]);
const FALLBACK_AUTO_SUBTITLE_LANGS = new Set(["en", "es", "ja"]);

export function updateProbeSize() {
  const selected = $("quality").value;
  if (selected) {
    state.probe.size = state.probe.formats.get(selected) || null;
    return;
  }
  const sizes = [...state.probe.formats.values()].filter((size) => Number(size) > 0);
  state.probe.size = sizes.length > 0 ? Math.max(...sizes) : null;
}

export function setProbeStatus(text, kind) {
  const status = $("probe-status");
  if (!status) return;
  status.textContent = text;
  status.hidden = !text;
  if (kind) status.dataset.status = kind;
  else delete status.dataset.status;
  if (!text) status.removeAttribute("title");
}

export function updateProbeButtons() {
  const button = $("probe-again");
  if (!button) return;
  const url = $("url").value.trim();
  button.hidden = !url;
  if (!state.probe.loading) setBusy(button, false, "Re-analizar");
}

export function clearProbeFeedback() {
  state.probe.loading = false;
  state.probe.requestId += 1;
  state.probe.url = "";
  setProbeStatus("", "");
  const button = $("probe-again");
  if (button) setBusy(button, false, "Re-analizar");
  updateProbeButtons();
}

export function clearProbeResults() {
  clearProbeFeedback();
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
  $("quality").textContent = "";
  $("subtitle-tracks-container").textContent = "";
  updateSubtitleControls();
}

function normalizeSubtitleTrack(raw) {
  if (!raw || typeof raw !== "object") return null;
  const language = String(raw.language || "").trim();
  if (!language) return null;
  const name =
    typeof raw.name === "string" && raw.name.trim() ? raw.name.trim() : null;
  return {
    language,
    automatic: Boolean(raw.automatic),
    forced: Boolean(raw.forced),
    name,
    formats: Array.isArray(raw.formats)
      ? raw.formats.filter((item) => typeof item === "string")
      : [],
  };
}

function subtitleTrackKey(track) {
  return `${track.language}\u0000${track.automatic ? 1 : 0}\u0000${track.forced ? 1 : 0}`;
}

function uniqueSubtitleTracks(tracks) {
  const seen = new Set();
  const result = [];
  for (const raw of Array.isArray(tracks) ? tracks : []) {
    const track = normalizeSubtitleTrack(raw);
    if (!track) continue;
    const key = subtitleTrackKey(track);
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(track);
  }
  return result;
}

export function subtitleTracksFromSettings(settings) {
  settings = settings || {};
  const source =
    Array.isArray(settings.subtitles) && settings.subtitles.length > 0
      ? settings.subtitles
      : settings.subtitle
        ? [
            {
              language: settings.subtitle,
              automatic: Boolean(settings.automatic_subtitle),
              forced: false,
              name: null,
            },
          ]
        : [];
  return uniqueSubtitleTracks(source);
}

function subtitleTracksFromProbe(data) {
  const tracks = uniqueSubtitleTracks(data.subtitle_tracks);
  if (tracks.length > 0) return tracks;
  const manual = Array.isArray(data.subtitles) ? data.subtitles : [];
  const automatic = Array.isArray(data.automatic_captions) ? data.automatic_captions : [];
  const fallback = [];
  for (const language of manual) {
    fallback.push({ language, automatic: false, forced: false, name: null });
  }
  for (const language of automatic) {
    if (!FALLBACK_AUTO_SUBTITLE_LANGS.has(language)) continue;
    fallback.push({ language, automatic: true, forced: false, name: null });
  }
  return uniqueSubtitleTracks(fallback);
}

export function selectedSubtitleTracks() {
  const box = $("subtitle-tracks-container");
  const inputs = box ? [...box.querySelectorAll('input[type="checkbox"]')] : [];
  if (inputs.length === 0) {
    return uniqueSubtitleTracks(state.probe.pendingSubtitles).map((track) => ({
      language: track.language,
      automatic: track.automatic,
      forced: track.forced,
      name: track.name,
    }));
  }
  return inputs
    .filter((input) => input.checked)
    .map((input) => ({
      language: input.dataset.language || "",
      automatic: input.dataset.automatic === "1",
      forced: input.dataset.forced === "1",
      name: input.dataset.name || null,
    }))
    .filter((track) => track.language);
}

export function syncSubtitleSelection(tracks) {
  const box = $("subtitle-tracks-container");
  const inputs = box ? [...box.querySelectorAll('input[type="checkbox"]')] : [];
  if (inputs.length === 0) return false;
  const selected = new Set(tracks.map(subtitleTrackKey));
  for (const input of inputs) {
    input.checked = selected.has(input.dataset.key || "");
  }
  updateSubtitleControls();
  return true;
}

export function updateSubtitleControls() {
  const box = $("subtitle-tracks-container");
  if (!box) return;
  const inputs = [...box.querySelectorAll('input[type="checkbox"]')];
  const available = inputs.length > 0;
  const anyChecked = inputs.some((input) => input.checked);
  const empty = $("subtitle-empty");
  const options = $("subtitle-options");
  const format = $("subtitle-format");
  const embed = $("embed-subtitles");
  const selectAll = $("subtitles-select-all");
  const selectNone = $("subtitles-select-none");
  if (empty) empty.hidden = available;
  if (options) options.hidden = !available;
  if (format) format.disabled = !anyChecked;
  if (embed) embed.disabled = !anyChecked;
  if (selectAll) selectAll.disabled = !available;
  if (selectNone) selectNone.disabled = !anyChecked;
}

export function selectAllSubtitles(checked) {
  const box = $("subtitle-tracks-container");
  if (!box) return;
  for (const input of box.querySelectorAll('input[type="checkbox"]')) {
    input.checked = checked;
  }
  updateSubtitleControls();
}

function renderSubtitleTracks(tracks) {
  const box = $("subtitle-tracks-container");
  box.textContent = "";
  state.subtitles.clear();
  const pendingKeys = new Set(
    uniqueSubtitleTracks(state.probe.pendingSubtitles).map(subtitleTrackKey)
  );
  for (const track of tracks) {
    const key = subtitleTrackKey(track);
    state.subtitles.set(key, track);
    const label = document.createElement("label");
    label.className = "check subtitle-track";
    const check = document.createElement("input");
    check.type = "checkbox";
    check.value = key;
    check.dataset.key = key;
    check.dataset.language = track.language;
    check.dataset.automatic = track.automatic ? "1" : "0";
    check.dataset.forced = track.forced ? "1" : "0";
    if (track.name) check.dataset.name = track.name;
    check.checked = pendingKeys.has(key);
    check.addEventListener("change", updateSubtitleControls);
    label.append(check, textSpan(track.language, "subtitle-track-language"));
    if (
      track.name &&
      track.name.toLocaleLowerCase("es") !== track.language.toLocaleLowerCase("es")
    ) {
      label.append(textSpan(track.name, "subtitle-track-name"));
    }
    if (track.automatic) label.append(textSpan("auto", "subtitle-badge"));
    if (track.forced) label.append(textSpan("forzado", "subtitle-badge forced"));
    box.append(label);
  }
  state.probe.pendingSubtitles = [];
  updateSubtitleControls();
}

export function renderPlaylist(playlist) {
  const box = $("playlist-box");
  const list = $("playlist-entries");
  state.probe.playlist = playlist && playlist.count > 1 ? playlist : null;
  state.probe.selectedItems.clear();
  list.textContent = "";
  if (!state.probe.playlist) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  $("playlist-summary").textContent = `Lista «${playlist.title}»: ${playlist.count} entradas.`;
  const entries = Array.isArray(playlist.entries) ? playlist.entries : [];
  for (const entry of entries) {
    const label = document.createElement("label");
    label.className = "chip playlist-entry";
    const check = document.createElement("input");
    check.type = "checkbox";
    check.value = String(entry.index);
    check.addEventListener("change", () => {
      const index = Number(entry.index);
      if (check.checked) state.probe.selectedItems.add(index);
      else state.probe.selectedItems.delete(index);
      const itemsMode = document.querySelector(
        'input[name="playlist-mode"][value="items"]'
      );
      if (itemsMode) itemsMode.checked = true;
    });
    const text = entry.title || `Entrada ${entry.index}`;
    const duration = formatDuration(entry.duration);
    label.append(
      check,
      textSpan(
        duration ? `${entry.index}. ${text} (${duration})` : `${entry.index}. ${text}`
      )
    );
    list.append(label);
  }
  const single = document.querySelector('input[name="playlist-mode"][value="single"]');
  if (single) single.checked = true;
}

export function playlistSelection() {
  const playlist = state.probe.playlist;
  if (!playlist) return { playlist: "single", playlist_items: [] };
  const mode = document.querySelector('input[name="playlist-mode"]:checked');
  const value = mode ? mode.value : "single";
  if (value === "items") {
    const items = [...state.probe.selectedItems].sort((a, b) => a - b);
    if (items.length === 0) {
      toast("Marca al menos una entrada de la lista.");
      return null;
    }
    return { playlist: "items", playlist_items: items };
  }
  return { playlist: value === "all" ? "all" : "single", playlist_items: [] };
}

export function renderProbe(data) {
  state.subtitles.clear();
  state.probe.title = data.title || "";
  state.probe.size = null;
  state.probe.formats.clear();
  renderPlaylist(data.playlist);

  $("probe-title").textContent = data.title || "Sin título";
  const meta = [];
  if (data.site) meta.push(data.site);
  if (data.uploader) meta.push(data.uploader);
  if (data.duration) meta.push(formatDuration(data.duration));
  $("probe-meta").textContent = meta.join(" · ");

  const formats = Array.isArray(data.formats) ? data.formats : [];
  const sources = Array.isArray(data.sources) ? data.sources : [];
  const allFormats = formats.concat(
    ...sources.map((source) => (Array.isArray(source.formats) ? source.formats : []))
  );

  const bestByHeight = new Map();
  for (const format of allFormats) {
    const height = Number(format.height) || 0;
    if (!height) continue;
    const key = String(height);
    const current = bestByHeight.get(key);
    const fps = Number(format.fps) || 0;
    const currentFps = current ? Number(current.fps) || 0 : -1;
    if (!current || fps > currentFps) {
      bestByHeight.set(key, format);
    }
  }

  const quality = $("quality");
  quality.textContent = "";
  const best = document.createElement("option");
  best.value = "";
  best.textContent = "Mejor disponible";
  quality.append(best);
  const heights = [...bestByHeight.keys()].sort((a, b) => Number(b) - Number(a));
  for (const height of heights) {
    const format = bestByHeight.get(height);
    state.probe.formats.set(String(height), Number(format.filesize) || null);
    const bits = [`${height}p`];
    if (format.fps) bits.push(`${Math.round(Number(format.fps))} fps`);
    const codec = format.codec || format.codecs;
    if (codec) bits.push(String(codec).split(".")[0]);
    if (format.filesize) bits.push(formatBytes(format.filesize));
    else if (format.bandwidth) bits.push(`${Math.round(Number(format.bandwidth) / 1000)} kbps`);
    const option = document.createElement("option");
    option.value = height;
    option.textContent = bits.join(" · ");
    quality.append(option);
  }

  if (
    state.probe.pendingQuality &&
    [...quality.options].some((option) => option.value === state.probe.pendingQuality)
  ) {
    quality.value = state.probe.pendingQuality;
    state.probe.pendingQuality = "";
  }
  updateProbeSize();
  renderSubtitleTracks(subtitleTracksFromProbe(data));

  $("probe-result").hidden = false;
}

export function probeAdvancedOnOpen() {
  const details = $("download-advanced");
  if (!details || !details.open) return;
  const url = $("url").value.trim();
  if (!url || state.probe.loading || state.probe.url === url) return;
  probe();
}

export async function probe({ force = false } = {}) {
  const url = $("url").value.trim();
  if (!url) {
    setProbeStatus("Escribe una URL para analizarla.", "warning");
    updateProbeButtons();
    return;
  }
  if (state.probe.loading) return;
  if (!force && state.probe.url === url) {
    updateProbeButtons();
    return;
  }
  const requestId = ++state.probe.requestId;
  state.probe.loading = true;
  setProbeStatus("Analizando URL…", "loading");
  const again = $("probe-again");
  if (again) setBusy(again, true, "Analizando…");
  try {
    const data = await api("/api/probe", {
      method: "POST",
      body: {
        url,
        cookies: $("cookies").value || null,
        server: $("server").value || null,
      },
    });
    if (requestId !== state.probe.requestId) return;
    state.probe.url = url;
    renderProbe(data);
    setProbeStatus("", "");
  } catch (error) {
    if (requestId !== state.probe.requestId) return;
    $("probe-result").hidden = true;
    $("playlist-box").hidden = true;
    state.probe.playlist = null;
    state.probe.url = "";
    setProbeStatus(
      "No se pudo analizar la URL. Puedes descargar igualmente con la mejor calidad.",
      "error"
    );
    const status = $("probe-status");
    if (status) status.title = error.message || "";
  } finally {
    if (requestId === state.probe.requestId) {
      state.probe.loading = false;
      if (again) setBusy(again, false, "Re-analizar");
      updateProbeButtons();
    }
  }
}
