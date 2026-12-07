/**
 * Conversión: vista previa, metadatos, modo lote y envío del trabajo.
 */

import { api } from "./api.js";
import { selectedPreset } from "./downloads.js";
import { refreshJobs, showDuplicate, startJobCard } from "./jobs.js";
import { CONVERT_OPTIONS, state } from "./state.js";
import { $, previewRow, setBusy, toast } from "./ui.js";
import { splitTags, textSpan, uniqueTags } from "./utils.js";

export function collectConvertSettings() {
  const action = $("convert-action").value;
  const settings = {
    action,
    value: (CONVERT_OPTIONS[action] || []).length > 0 ? $("convert-value").value : null,
    title: $("convert-title").value.trim() || null,
    genre: $("convert-genre").value.trim() || null,
    tags: [...state.convert.tags],
    rating: $("convert-rating").value === "" ? null : Number($("convert-rating").value),
  };
  if (action === "trim") {
    settings.start = Number($("trim-start").value);
    settings.end = Number($("trim-end").value);
  }
  return settings;
}

export function applyConvertSettingsToForm(settings) {
  if (settings.action) $("convert-action").value = settings.action;
  updateConvertFields();
  if (settings.value !== null && settings.value !== undefined) {
    $("convert-value").value = String(settings.value);
  }
  if (settings.start !== null && settings.start !== undefined) {
    $("trim-start").value = settings.start;
  }
  if (settings.end !== null && settings.end !== undefined) {
    $("trim-end").value = settings.end;
  }
  $("convert-title").value = settings.title || "";
  $("convert-genre").value = settings.genre || "";
  state.convert.tags = uniqueTags(settings.tags || []);
  renderConvertTagChips();
  $("convert-rating").value =
    settings.rating === null || settings.rating === undefined ? "" : String(settings.rating);
  if (settings.output_dir) $("convert-output").value = settings.output_dir;
  if (settings.name) $("convert-name").value = settings.name;
  if (settings.path) $("convert-path").value = settings.path;
  scheduleConvertPreview();
}

export function applyConvertPreset() {
  const preset = selectedPreset("convert");
  if (!preset) {
    toast("Selecciona un preset de conversión.");
    return;
  }
  applyConvertSettingsToForm(preset.settings || {});
  toast(`Preset «${preset.name}» aplicado.`, "success");
}

export function renderConvertTagChips() {
  const box = $("convert-tags-chips");
  box.textContent = "";
  box.hidden = state.convert.tags.length === 0;
  for (const tag of state.convert.tags) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip removable";
    chip.title = `Quitar ${tag}`;
    chip.append(textSpan(tag), textSpan("×", "chip-remove"));
    chip.addEventListener("click", () => {
      const key = tag.toLocaleLowerCase("es");
      state.convert.tags = state.convert.tags.filter(
        (item) => item.toLocaleLowerCase("es") !== key
      );
      renderConvertTagChips();
    });
    box.append(chip);
  }
}

export function commitConvertTags() {
  const input = $("convert-tags-input");
  const values = splitTags(input.value);
  if (values.length === 0) return;
  state.convert.tags = uniqueTags([...state.convert.tags, ...values]);
  input.value = "";
  renderConvertTagChips();
}

export function renderConvertPreview(data) {
  const source = data.source || {};
  const estimate = data.estimate || {};

  const sourceList = $("convert-source");
  sourceList.textContent = "";
  previewRow(sourceList, "Archivo", source.name);
  previewRow(sourceList, "Tamaño", source.size_label);
  previewRow(sourceList, "Duración", source.duration_label);
  if (source.resolution) {
    const fps = source.fps ? ` · ${source.fps} fps` : "";
    previewRow(sourceList, "Resolución", `${source.resolution}${fps}`);
  }
  previewRow(sourceList, "Vídeo", source.video_codec);
  previewRow(sourceList, "Audio", source.audio_codec);
  previewRow(sourceList, "Contenedor", source.format_name);

  const estimateList = $("convert-estimate");
  estimateList.textContent = "";
  const container = String(estimate.container || "")
    .replace(/^\./, "")
    .toUpperCase();
  previewRow(estimateList, "Formato", container || "—");
  previewRow(
    estimateList,
    "Tamaño aproximado",
    estimate.size_label || (estimate.action === "info" ? "Sin archivo" : "—")
  );
  previewRow(estimateList, "Duración", estimate.duration_label);
  previewRow(estimateList, "Resolución", estimate.resolution);
  previewRow(estimateList, "Vídeo", estimate.video);
  previewRow(estimateList, "Audio", estimate.audio);
  $("convert-estimate-note").textContent = estimate.note || "";

  const modes = {
    xtra: "Título, género, etiquetas y clasificación se incrustan en el archivo.",
    native: "Título, género y etiquetas se guardan como metadatos del contenedor.",
    none: "Este formato no admite metadatos incrustados.",
  };
  $("convert-embed-hint").textContent = modes[estimate.metadata_mode] || "";
  $("convert-metadata-block").hidden = estimate.action === "info";

  const metadata = data.metadata || {};
  if (source.path !== state.convert.loadedPath) {
    state.convert.loadedPath = source.path || "";
    $("convert-title").value = metadata.title || "";
    $("convert-genre").value = metadata.genre || "";
    state.convert.tags = uniqueTags(metadata.tags || []);
    renderConvertTagChips();
    $("convert-rating").value =
      metadata.rating === null || metadata.rating === undefined
        ? ""
        : String(metadata.rating);
  }
}

export async function loadConvertPreview() {
  if (batchMode()) {
    $("convert-preview").hidden = true;
    return;
  }
  const path = $("convert-path").value.trim();
  const card = $("convert-preview");
  const status = $("convert-preview-status");
  if (!path) {
    card.hidden = true;
    status.textContent = "";
    state.convert.loadedPath = "";
    return;
  }
  const action = $("convert-action").value;
  const body = { path, action };
  if ((CONVERT_OPTIONS[action] || []).length > 0) {
    body.value = $("convert-value").value;
  }
  if (action === "trim") {
    const start = Number($("trim-start").value);
    const end = Number($("trim-end").value);
    if (Number.isFinite(start) && Number.isFinite(end)) {
      body.start = start;
      body.end = end;
    }
  }
  const requestId = ++state.convert.requestId;
  status.textContent = "Calculando vista previa…";
  try {
    const data = await api("/api/convert/preview", { method: "POST", body });
    if (requestId !== state.convert.requestId) return;
    card.hidden = false;
    status.textContent = "";
    renderConvertPreview(data);
  } catch (error) {
    if (requestId !== state.convert.requestId) return;
    card.hidden = false;
    status.textContent = error.message;
    $("convert-source").textContent = "";
    $("convert-estimate").textContent = "";
    $("convert-estimate-note").textContent = "";
  }
}

export function scheduleConvertPreview() {
  if (batchMode()) {
    $("convert-preview").hidden = true;
    return;
  }
  window.clearTimeout(state.convert.timer);
  state.convert.timer = window.setTimeout(loadConvertPreview, 300);
}

export function batchMode() {
  return Boolean($("convert-batch").checked);
}

export function syncBatchMode() {
  const batch = batchMode();
  $("convert-single-field").hidden = batch;
  $("convert-batch-field").hidden = !batch;
  $("convert-name-field").hidden = batch;
  $("convert-name").disabled = batch;
  $("convert-path").required = !batch;
  $("convert-path").disabled = batch;
  if (batch) {
    $("convert-preview").hidden = true;
  } else {
    scheduleConvertPreview();
  }
}

export function convertConfiguration() {
  const action = $("convert-action").value;
  const body = { action };
  if ((CONVERT_OPTIONS[action] || []).length > 0) {
    body.value = $("convert-value").value;
  }
  if (action === "trim") {
    const start = Number($("trim-start").value);
    const end = Number($("trim-end").value);
    if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
    body.start = start;
    body.end = end;
  }
  if (action !== "info") {
    commitConvertTags();
    const title = $("convert-title").value.trim();
    const genre = $("convert-genre").value.trim();
    if (title) body.title = title;
    if (genre) body.genre = genre;
    if (state.convert.tags.length > 0) body.tags = state.convert.tags;
    const rating = $("convert-rating").value;
    if (rating !== "") body.rating = Number(rating);
    const outputDir = $("convert-output").value.trim();
    if (outputDir) body.output_dir = outputDir;
    const name = $("convert-name").value.trim();
    if (!batchMode() && name) body.name = name;
  }
  return body;
}

export function updateConvertFields() {
  const action = $("convert-action").value;
  const options = CONVERT_OPTIONS[action] || [];
  const valueField = $("convert-value-field");
  const value = $("convert-value");
  value.textContent = "";
  for (const [optionValue, label] of options) {
    const option = document.createElement("option");
    option.value = optionValue;
    option.textContent = label;
    value.append(option);
  }
  valueField.hidden = options.length === 0;
  const isTrim = action === "trim";
  $("trim-start-field").hidden = !isTrim;
  $("trim-end-field").hidden = !isTrim;
  scheduleConvertPreview();
}

export async function submitConvert(event) {
  event.preventDefault();
  const batch = batchMode();
  const path = $("convert-path").value.trim();
  const paths = batch
    ? [
        ...new Set(
          $("convert-paths")
            .value.split(/\r?\n/)
            .map((value) => value.trim())
            .filter(Boolean)
        ),
      ]
    : [];
  if (batch && paths.length === 0) {
    toast("Añade al menos un archivo para convertir.");
    return;
  }
  if (!batch && !path) {
    toast("Indica el archivo que quieres convertir.");
    return;
  }
  const body = convertConfiguration();
  if (!body) {
    toast("Indica un inicio y un fin válidos.");
    return;
  }
  if (batch) body.paths = paths;
  else body.path = path;
  setBusy($("convert-button"), true, "Iniciando…");
  try {
    if (batch) {
      const result = await api("/api/convert/batch", { method: "POST", body });
      const jobs = Array.isArray(result.jobs) ? result.jobs : [];
      const errors = Array.isArray(result.errors) ? result.errors : [];
      if (jobs.length > 0) {
        state.tracked.convert = jobs[0].id;
        startJobCard("convert");
      }
      if (errors.length > 0) {
        const first = errors[0];
        toast(
          `${jobs.length} en cola y ${errors.length} con error. ${first.detail}`,
          "warning"
        );
      } else {
        toast(
          `${jobs.length} conversión${jobs.length === 1 ? "" : "es"} en cola.`,
          "success"
        );
      }
      await refreshJobs();
      return;
    }
    const job = await api("/api/convert", { method: "POST", body });
    state.tracked.convert = job.id;
    startJobCard("convert");
    await refreshJobs();
  } catch (error) {
    if (error.status === 409 && error.jobId) {
      showDuplicate(error, "convert");
    } else {
      toast(error.message, error.status === 409 ? "warning" : "error");
    }
  } finally {
    setBusy($("convert-button"), false, "Convertir");
  }
}

export async function browse(kind, target) {
  try {
    const data = await api("/api/browse", { method: "POST", body: { kind } });
    if (kind === "files") {
      const paths = Array.isArray(data.paths) ? data.paths : [];
      if (paths.length > 0) {
        const box = $(target);
        const existing = box.value
          .split(/\r?\n/)
          .map((value) => value.trim())
          .filter(Boolean);
        box.value = [...new Set([...existing, ...paths])].join("\n");
        syncBatchMode();
      }
      return;
    }
    if (!data.cancelled && data.path) {
      $(target).value = data.path;
      if (target === "convert-path") scheduleConvertPreview();
    }
  } catch (error) {
    toast(error.message);
  }
}
