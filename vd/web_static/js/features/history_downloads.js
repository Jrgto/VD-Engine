/**
 * Historial de descargas: filtros, facetas, carga, edición y acciones de lote.
 */

import { api } from "../api.js";
import { requestRepeatDownload } from "../core/events.js";
import { state } from "../state.js";
import { $, fillDatalist, setBusy, toast } from "../ui.js";
import { hasTag, splitTags, textSpan } from "../utils.js";
import {
  configureHistoryItems,
  renderDownloadHistory,
  renderHistoryMessage,
} from "./history_download_items.js";

let historySearchTimer = null;

export function scheduleHistorySearch() {
  window.clearTimeout(historySearchTimer);
  historySearchTimer = window.setTimeout(() => {
    state.history.query = $("history-search").value.trim();
    loadDownloadHistory();
  }, 250);
}

export function historyHasFilters() {
  return (
    state.history.selectedTags.size > 0 ||
    Boolean(state.history.genre) ||
    Boolean(state.history.query) ||
    Boolean(state.history.dateFrom) ||
    Boolean(state.history.dateTo) ||
    Boolean(state.history.minSize) ||
    Boolean(state.history.maxSize) ||
    Boolean(state.history.minRating)
  );
}

export function historyParams() {
  const params = new URLSearchParams();
  params.set("limit", "200");
  if (state.history.query) params.set("q", state.history.query);
  if (state.history.genre) params.set("genre", state.history.genre);
  if (state.history.sort) params.set("sort", state.history.sort);
  if (state.history.dateFrom) params.set("date_from", state.history.dateFrom);
  if (state.history.dateTo) params.set("date_to", state.history.dateTo);
  if (state.history.minSize) {
    params.set("min_size", String(Math.round(Number(state.history.minSize) * 1024 * 1024)));
  }
  if (state.history.maxSize) {
    params.set("max_size", String(Math.round(Number(state.history.maxSize) * 1024 * 1024)));
  }
  if (state.history.minRating) params.set("min_rating", state.history.minRating);
  params.set("tag_mode", state.history.tagMode);
  for (const tag of state.history.selectedTags) params.append("tags", tag);
  return params;
}

export function renderHistoryFacets() {
  const tags = state.history.tags;
  const genres = state.history.genres;
  fillDatalist("tag-options", tags);
  fillDatalist("genre-options", genres);

  const genreSelect = $("history-genre-filter");
  const currentGenre = state.history.genre;
  genreSelect.textContent = "";
  const allGenres = document.createElement("option");
  allGenres.value = "";
  allGenres.textContent = "Todos";
  genreSelect.append(allGenres);
  for (const genre of genres) {
    const option = document.createElement("option");
    option.value = genre.name;
    option.textContent = `${genre.name} (${genre.count})`;
    genreSelect.append(option);
  }
  if (currentGenre && !genres.some((genre) => genre.name === currentGenre)) {
    const option = document.createElement("option");
    option.value = currentGenre;
    option.textContent = currentGenre;
    genreSelect.append(option);
  }
  genreSelect.value = currentGenre;

  const filterBox = $("history-tag-filters");
  filterBox.textContent = "";
  if (tags.length === 0) {
    filterBox.append(textSpan("Sin etiquetas todavía.", "muted"));
  }
  for (const tag of tags) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip filter-chip";
    if (hasTag(state.history.selectedTags, tag.name)) chip.classList.add("active");
    chip.title = `Filtrar por ${tag.name}`;
    chip.append(textSpan(tag.name), textSpan(String(tag.count), "chip-count"));
    chip.addEventListener("click", () => toggleHistoryTag(tag.name));
    filterBox.append(chip);
  }

  const active = historyHasFilters();
  $("history-clear-filters").hidden = !active;
}

export function toggleHistoryTag(tag) {
  if (hasTag(state.history.selectedTags, tag)) {
    const key = String(tag).toLocaleLowerCase("es");
    for (const item of [...state.history.selectedTags]) {
      if (item.toLocaleLowerCase("es") === key) state.history.selectedTags.delete(item);
    }
  } else {
    state.history.selectedTags.add(tag);
  }
  loadDownloadHistory();
}

export function clearHistoryFilters() {
  state.history.selectedTags.clear();
  state.history.genre = "";
  state.history.query = "";
  state.history.dateFrom = "";
  state.history.dateTo = "";
  state.history.minSize = "";
  state.history.maxSize = "";
  state.history.minRating = "";
  $("history-search").value = "";
  $("history-genre-filter").value = "";
  $("history-date-from").value = "";
  $("history-date-to").value = "";
  $("history-min-size").value = "";
  $("history-max-size").value = "";
  $("history-min-rating").value = "";
  loadDownloadHistory();
}

export async function openHistoryEntry(entry, kind) {
  try {
    await api(`/api/history/${entry.id}/open`, { method: "POST", body: { kind } });
    toast(kind === "folder" ? "Carpeta abierta." : "Archivo abierto.", "success");
  } catch (error) {
    toast(error.message);
  }
}

function filterHistoryByGenre(genre) {
  state.history.genre = genre;
  $("history-genre-filter").value = genre;
  loadDownloadHistory();
}

export function applyFacets(facets) {
  state.history.tags = Array.isArray(facets.tags) ? facets.tags : [];
  state.history.genres = Array.isArray(facets.genres) ? facets.genres : [];
  renderHistoryFacets();
}

export async function loadFacets() {
  try {
    applyFacets(await api("/api/history/facets"));
  } catch {
    // Servidor antiguo o historial aún vacío: las sugerencias son opcionales.
  }
}

export async function loadDownloadHistory() {
  try {
    const params = historyParams();

    const [data, facets] = await Promise.all([
      api(`/api/history?${params.toString()}`),
      api("/api/history/facets"),
    ]);
    state.history.downloads = Array.isArray(data.downloads) ? data.downloads : [];
    state.history.total = Number(data.total) || state.history.downloads.length;
    applyFacets(facets);

    const visible = new Set(state.history.downloads.map((entry) => entry.id));
    for (const id of [...state.history.selected]) {
      if (!visible.has(id)) state.history.selected.delete(id);
    }
    renderDownloadHistory();
  } catch (error) {
    if (error.status === 404) {
      renderHistoryMessage(
        "El servidor web está desactualizado. Cierra la ventana de vd web y vuelve a abrirla para activar el historial."
      );
      toast("Servidor web desactualizado: reinicia vd web.", "error");
      return;
    }
    toast(`No se pudo cargar el historial: ${error.message}`);
  }
}

export async function deleteHistoryEntry(id) {
  if (!window.confirm("¿Borrar esta entrada del historial?")) return;
  try {
    await api(`/api/history/${id}`, { method: "DELETE" });
    state.history.selected.delete(id);
    await loadDownloadHistory();
  } catch (error) {
    toast(error.message);
  }
}

export async function clearDownloadHistory() {
  if (
    !window.confirm(
      "¿Vaciar todo el historial de descargas? No se borrarán los archivos."
    )
  ) {
    return;
  }
  try {
    await api("/api/history", { method: "DELETE" });
    state.history.selected.clear();
    await loadDownloadHistory();
  } catch (error) {
    toast(error.message);
  }
}

export function exportDownloadHistory(format) {
  const params = historyParams();
  params.delete("limit");
  params.set("format", format);
  window.location.assign(`/api/history/export?${params.toString()}`);
  toast(`Exportando ${format.toUpperCase()}…`, "success");
}

export async function saveHistoryEdit(id, editor) {
  const tags = splitTags(editor.querySelector(".edit-tags").value);
  const genre = editor.querySelector(".edit-genre").value.trim();
  const ratingValue = editor.querySelector(".edit-rating").value;
  const rating = ratingValue === "" ? null : Number(ratingValue);
  try {
    await api(`/api/history/${id}`, { method: "PATCH", body: { tags, genre, rating } });
    await loadDownloadHistory();
    toast("Metadatos actualizados.", "success");
  } catch (error) {
    toast(error.message);
  }
}

export async function embedHistoryEntry(entry, button) {
  setBusy(button, true, "Incrustando metadatos…");
  try {
    await api(`/api/history/${entry.id}/embed`, { method: "POST", body: {} });
    toast("Metadatos incrustados en el archivo.", "success");
  } catch (error) {
    toast(error.message);
  } finally {
    setBusy(button, false, "Incrustar metadatos");
  }
}

export async function bulkTagHistory(mode) {
  const ids = [...state.history.selected];
  const tags = splitTags($("history-bulk-tags").value);
  if (ids.length === 0) {
    toast("Selecciona al menos una descarga.");
    return;
  }
  if (tags.length === 0) {
    toast("Escribe al menos una etiqueta.");
    return;
  }
  try {
    const data = await api("/api/history/bulk", {
      method: "POST",
      body: { ids, tags, mode },
    });
    const updated = Number(data.updated) || 0;
    $("history-bulk-tags").value = "";
    toast(
      `${updated} entrada${updated === 1 ? "" : "s"} actualizada${
        updated === 1 ? "" : "s"
      }.`,
      "success"
    );
    await loadDownloadHistory();
  } catch (error) {
    toast(error.message);
  }
}

configureHistoryItems({
  toggleTag: toggleHistoryTag,
  filterGenre: filterHistoryByGenre,
  saveEdit: saveHistoryEdit,
  deleteEntry: deleteHistoryEntry,
  embedEntry: embedHistoryEntry,
  openEntry: openHistoryEntry,
  repeatDownload: (entry) => requestRepeatDownload(entry),
  hasFilters: historyHasFilters,
});
