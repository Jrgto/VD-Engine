/**
 * Renderizado de las tarjetas del historial de descargas.
 *
 * Este módulo solo construye DOM. Las acciones (filtrar, borrar, repetir,
 * guardar metadatos…) se inyectan desde `history_downloads.js` para que las
 * features no se importen entre sí.
 */

import { state } from "../state.js";
import { $ } from "../ui.js";
import {
  formatBytes,
  formatDate,
  formatDuration,
  supportsEmbed,
  tagsToText,
  textSpan,
} from "../utils.js";

let actions = {
  toggleTag: () => {},
  filterGenre: () => {},
  saveEdit: () => {},
  deleteEntry: () => {},
  embedEntry: () => {},
  openEntry: () => {},
  repeatDownload: () => {},
  hasFilters: () => false,
};

export function configureHistoryItems(next) {
  actions = { ...actions, ...next };
}

export function historySubtitleTracks(entry) {
  if (Array.isArray(entry.subtitles) && entry.subtitles.length > 0) {
    return entry.subtitles.filter((track) => track && track.language);
  }
  if (entry.subtitle) {
    return [
      {
        language: entry.subtitle,
        automatic: Boolean(entry.subtitle_auto),
        forced: false,
      },
    ];
  }
  return [];
}

export function renderBulkBar() {
  const count = state.history.selected.size;
  const bar = $("history-bulk");
  bar.hidden = count === 0;
  $("history-selection-count").textContent = `${count} seleccionada${
    count === 1 ? "" : "s"
  }`;
  $("history-select-all-row").hidden = state.history.downloads.length === 0;
}

export function syncSelectAll() {
  const downloads = state.history.downloads;
  const box = $("history-select-all");
  const selected = downloads.filter((entry) => state.history.selected.has(entry.id)).length;
  box.checked = downloads.length > 0 && selected === downloads.length;
  box.indeterminate = selected > 0 && selected < downloads.length;
}

export function createHistoryItem(entry) {
  const item = document.createElement("li");
  item.className = "download-item";
  if (state.history.selected.has(entry.id)) item.classList.add("selected");

  const head = document.createElement("div");
  head.className = "download-head";

  const checkLabel = document.createElement("label");
  checkLabel.className = "download-check";
  checkLabel.title = "Seleccionar para etiquetar en lote";
  const check = document.createElement("input");
  check.type = "checkbox";
  check.checked = state.history.selected.has(entry.id);
  check.addEventListener("change", () => {
    if (check.checked) state.history.selected.add(entry.id);
    else state.history.selected.delete(entry.id);
    item.classList.toggle("selected", check.checked);
    renderBulkBar();
    syncSelectAll();
  });
  checkLabel.append(check);
  const titleRow = document.createElement("div");
  titleRow.className = "download-title-row";
  titleRow.append(checkLabel, textSpan(entry.title || "Sin título", "download-title"));
  head.append(titleRow);

  const actionsBar = document.createElement("div");
  actionsBar.className = "download-actions";
  actionsBar.append(textSpan(formatDate(entry.created_at), "download-date"));

  const repeat = document.createElement("button");
  repeat.type = "button";
  repeat.className = "link";
  repeat.textContent = "Repetir";
  repeat.title = "Cargar esta descarga en el formulario";
  repeat.addEventListener("click", () => actions.repeatDownload(entry));
  actionsBar.append(repeat);

  if (entry.path) {
    const openFile = document.createElement("button");
    openFile.type = "button";
    openFile.className = "link";
    openFile.textContent = "Abrir";
    openFile.title = "Abrir el archivo descargado";
    openFile.addEventListener("click", () => actions.openEntry(entry, "file"));
    actionsBar.append(openFile);

    const openFolder = document.createElement("button");
    openFolder.type = "button";
    openFolder.className = "link";
    openFolder.textContent = "Carpeta";
    openFolder.title = "Abrir la carpeta del archivo";
    openFolder.addEventListener("click", () => actions.openEntry(entry, "folder"));
    actionsBar.append(openFolder);
  }

  const edit = document.createElement("button");
  edit.type = "button";
  edit.className = "link";
  edit.textContent = "Editar";
  actionsBar.append(edit);

  if (supportsEmbed(entry.path)) {
    const embed = document.createElement("button");
    embed.type = "button";
    embed.className = "link";
    embed.textContent = "Incrustar metadatos";
    embed.title = "Escribir las etiquetas y el género del historial dentro del MP4";
    embed.addEventListener("click", () => actions.embedEntry(entry, embed));
    actionsBar.append(embed);
  }

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "link danger";
  remove.textContent = "Borrar";
  remove.addEventListener("click", () => actions.deleteEntry(entry.id));
  actionsBar.append(remove);
  head.append(actionsBar);

  const meta = document.createElement("div");
  meta.className = "download-meta";
  if (entry.site) meta.append(textSpan(entry.site));
  meta.append(
    textSpan(entry.kind === "audio" ? "Audio" : "Vídeo"),
    textSpan(entry.size_bytes ? formatBytes(entry.size_bytes) : "Tamaño desconocido")
  );
  if (entry.height) meta.append(textSpan(`${entry.height}p`));
  const duration = formatDuration(entry.duration);
  if (duration) meta.append(textSpan(duration));
  if (entry.rating !== null && entry.rating !== undefined) {
    const value = Math.max(0, Math.min(99, Number(entry.rating) || 0));
    const stars = Math.round(value / 20);
    meta.append(
      textSpan(`${"★".repeat(stars)}${"☆".repeat(5 - stars)} (${value})`, "download-rating")
    );
  }
  if (entry.genre) {
    const genre = document.createElement("button");
    genre.type = "button";
    genre.className = "chip genre-chip";
    genre.textContent = entry.genre;
    genre.title = `Filtrar por género ${entry.genre}`;
    genre.addEventListener("click", () => actions.filterGenre(entry.genre));
    meta.append(genre);
  }
  if (/^https?:\/\//i.test(entry.source_url || "")) {
    const link = document.createElement("a");
    link.href = entry.source_url;
    link.target = "_blank";
    link.rel = "noreferrer noopener";
    link.textContent = "Ver origen";
    meta.append(link);
  }
  item.append(head, meta);

  const subtitleTracks = historySubtitleTracks(entry);
  if (subtitleTracks.length > 0) {
    const subtitles = document.createElement("div");
    subtitles.className = "chips download-subtitles";
    subtitles.append(textSpan("Subtítulos", "badge"));
    for (const track of subtitleTracks) {
      const chip = document.createElement("span");
      chip.className = "chip subtitle-chip";
      chip.append(textSpan(track.language, "subtitle-chip-language"));
      if (track.automatic) chip.append(textSpan("auto", "subtitle-badge"));
      if (track.forced) chip.append(textSpan("forzado", "subtitle-badge forced"));
      if (track.name) chip.title = track.name;
      subtitles.append(chip);
    }
    item.append(subtitles);
  }

  if (Array.isArray(entry.tags) && entry.tags.length > 0) {
    const tags = document.createElement("div");
    tags.className = "chips download-tags";
    for (const tag of entry.tags) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip tag-chip";
      chip.textContent = tag;
      chip.title = `Filtrar por ${tag}`;
      chip.addEventListener("click", () => actions.toggleTag(tag));
      tags.append(chip);
    }
    item.append(tags);
  }

  if (entry.error) item.append(textSpan(entry.error, "download-failure"));

  const editor = document.createElement("div");
  editor.className = "download-edit";
  editor.hidden = true;
  const grid = document.createElement("div");
  grid.className = "grid";

  const tagsField = document.createElement("div");
  tagsField.className = "field";
  const tagsLabel = document.createElement("label");
  tagsLabel.textContent = "Etiquetas";
  tagsLabel.htmlFor = `edit-tags-${entry.id}`;
  const tagsInput = document.createElement("input");
  tagsInput.type = "text";
  tagsInput.id = `edit-tags-${entry.id}`;
  tagsInput.className = "edit-tags";
  tagsInput.value = tagsToText(entry.tags);
  tagsInput.placeholder = "meme, tutorial…";
  tagsField.append(tagsLabel, tagsInput);

  const genreField = document.createElement("div");
  genreField.className = "field";
  const genreLabel = document.createElement("label");
  genreLabel.textContent = "Género";
  genreLabel.htmlFor = `edit-genre-${entry.id}`;
  const genreInput = document.createElement("input");
  genreInput.type = "text";
  genreInput.id = `edit-genre-${entry.id}`;
  genreInput.className = "edit-genre";
  genreInput.value = entry.genre || "";
  genreInput.placeholder = "Comedia, Drama…";
  genreField.append(genreLabel, genreInput);

  const ratingField = document.createElement("div");
  ratingField.className = "field";
  const ratingLabel = document.createElement("label");
  ratingLabel.textContent = "Clasificación";
  ratingLabel.htmlFor = `edit-rating-${entry.id}`;
  const ratingSelect = document.createElement("select");
  ratingSelect.id = `edit-rating-${entry.id}`;
  ratingSelect.className = "edit-rating";
  for (const [value, label] of [
    ["", "Sin clasificación"],
    ["20", "1 estrella"],
    ["40", "2 estrellas"],
    ["60", "3 estrellas"],
    ["80", "4 estrellas"],
    ["99", "5 estrellas"],
  ]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    ratingSelect.append(option);
  }
  ratingSelect.value =
    entry.rating === null || entry.rating === undefined ? "" : String(entry.rating);
  ratingField.append(ratingLabel, ratingSelect);
  grid.append(tagsField, genreField, ratingField);

  const buttons = document.createElement("div");
  buttons.className = "actions";
  const save = document.createElement("button");
  save.type = "button";
  save.className = "primary small";
  save.textContent = "Guardar";
  save.addEventListener("click", () => actions.saveEdit(entry.id, editor));
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "link";
  cancel.textContent = "Cancelar";
  cancel.addEventListener("click", () => {
    editor.hidden = true;
  });
  buttons.append(save, cancel);
  editor.append(grid, buttons);

  edit.addEventListener("click", () => {
    editor.hidden = !editor.hidden;
    if (!editor.hidden) tagsInput.focus();
  });

  item.append(editor);
  return item;
}

export function renderDownloadHistory() {
  const list = $("download-history");
  list.textContent = "";
  const { downloads, total } = state.history;
  const summary = $("download-history-summary");
  const active = actions.hasFilters();

  if (downloads.length === 0) {
    list.append(
      textSpan(
        active
          ? "Ninguna descarga coincide con los filtros."
          : "Sin descargas todavía.",
        "muted"
      )
    );
    summary.textContent = active
      ? "Prueba con otros filtros o límpialos."
      : "Se guardan el título, el tamaño, el origen y la fecha de cada descarga.";
    renderBulkBar();
    syncSelectAll();
    return;
  }

  summary.textContent = `${total} descarga${total === 1 ? "" : "s"}${
    active ? " con los filtros actuales" : " en el historial"
  }.`;
  for (const entry of downloads) list.append(createHistoryItem(entry));
  renderBulkBar();
  syncSelectAll();
}

export function renderHistoryMessage(message) {
  const list = $("download-history");
  list.textContent = "";
  list.append(textSpan(message, "muted"));
  $("download-history-summary").textContent = "";
  $("history-select-all-row").hidden = true;
  $("history-bulk").hidden = true;
}
