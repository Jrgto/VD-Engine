/**
 * Historial de conversiones: búsqueda, listado y acciones.
 */

import { api } from "../api.js";
import { CONVERSION_LABELS, state } from "../state.js";
import { $, toast } from "../ui.js";
import { fileName, formatBytes, formatDate, textSpan } from "../utils.js";

let conversionsSearchTimer = null;

export function scheduleConversionsSearch() {
  window.clearTimeout(conversionsSearchTimer);
  conversionsSearchTimer = window.setTimeout(() => {
    state.conversions.query = $("conversions-search").value.trim();
    loadConversions();
  }, 250);
}

export function conversionActionLabel(entry) {
  const base = CONVERSION_LABELS[entry.action] || entry.action || "Conversión";
  return entry.value ? `${base} · ${entry.value}` : base;
}

export async function openConversionEntry(entry, kind) {
  try {
    await api(`/api/conversions/${entry.id}/open`, { method: "POST", body: { kind } });
    toast(kind === "folder" ? "Carpeta abierta." : "Archivo abierto.", "success");
  } catch (error) {
    toast(error.message);
  }
}

export function createConversionItem(entry) {
  const item = document.createElement("li");
  item.className = "download-item";

  const head = document.createElement("div");
  head.className = "download-head";
  const titleRow = document.createElement("div");
  titleRow.className = "download-title-row";
  titleRow.append(
    textSpan(entry.title || fileName(entry.output_path) || "Sin título", "download-title")
  );
  head.append(titleRow);

  const actions = document.createElement("div");
  actions.className = "download-actions";
  actions.append(textSpan(formatDate(entry.created_at), "download-date"));

  if (entry.output_path) {
    const openFile = document.createElement("button");
    openFile.type = "button";
    openFile.className = "link";
    openFile.textContent = "Abrir";
    openFile.addEventListener("click", () => openConversionEntry(entry, "file"));
    actions.append(openFile);

    const openFolder = document.createElement("button");
    openFolder.type = "button";
    openFolder.className = "link";
    openFolder.textContent = "Carpeta";
    openFolder.addEventListener("click", () => openConversionEntry(entry, "folder"));
    actions.append(openFolder);
  }

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "link danger";
  remove.textContent = "Borrar";
  remove.addEventListener("click", () => deleteConversion(entry.id));
  actions.append(remove);
  head.append(actions);

  const meta = document.createElement("div");
  meta.className = "download-meta";
  meta.append(
    textSpan(conversionActionLabel(entry)),
    textSpan(entry.size_bytes ? formatBytes(entry.size_bytes) : "Tamaño desconocido")
  );
  if (entry.status && entry.status !== "done") meta.append(textSpan(entry.status));
  item.append(head, meta);

  const path = document.createElement("div");
  path.className = "conversion-path";
  const source = entry.source_path ? fileName(entry.source_path) : "origen";
  const output = entry.output_path ? fileName(entry.output_path) : "sin archivo";
  path.textContent = `${source} → ${output}`;
  item.append(path);

  if (entry.error) item.append(textSpan(entry.error, "download-failure"));
  return item;
}

export function renderConversions() {
  const list = $("conversions-list");
  list.textContent = "";
  const { items, total, query } = state.conversions;
  $("conversions-summary").textContent = items.length
    ? `${total} conversión${total === 1 ? "" : "es"}${
        query ? " con la búsqueda actual" : " en el historial"
      }.`
    : query
      ? "Ninguna conversión coincide con la búsqueda."
      : "Aquí aparecen las conversiones completadas desde la web.";
  if (items.length === 0) {
    list.append(textSpan("Sin conversiones todavía.", "muted"));
    return;
  }
  for (const entry of items) list.append(createConversionItem(entry));
}

export async function loadConversions() {
  try {
    const params = new URLSearchParams();
    params.set("limit", "200");
    if (state.conversions.query) params.set("q", state.conversions.query);
    const data = await api(`/api/conversions?${params.toString()}`);
    state.conversions.items = Array.isArray(data.conversions) ? data.conversions : [];
    state.conversions.total = Number(data.total) || state.conversions.items.length;
    renderConversions();
  } catch (error) {
    toast(`No se pudo cargar el historial de conversiones: ${error.message}`);
  }
}

export async function deleteConversion(id) {
  if (!window.confirm("¿Borrar esta conversión del historial?")) return;
  try {
    await api(`/api/conversions/${id}`, { method: "DELETE" });
    await loadConversions();
  } catch (error) {
    toast(error.message);
  }
}

export async function clearConversions() {
  if (!window.confirm("¿Vaciar todo el historial de conversiones?")) return;
  try {
    await api("/api/conversions", { method: "DELETE" });
    await loadConversions();
  } catch (error) {
    toast(error.message);
  }
}
