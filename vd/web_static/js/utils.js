/**
 * Utilidades puras compartidas por la interfaz web.
 *
 * No dependen del estado de la aplicación ni de la API: solo formatean datos y
 * normalizan texto. Al ser un módulo ES se importan de forma explícita y ya no
 * se exponen como variable global.
 */

export const MAX_TAGS = 20;

export function formatBytes(value) {
  const size = Number(value);
  if (!Number.isFinite(size) || size <= 0) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let index = 0;
  let number = size;
  while (number >= 1024 && index < units.length - 1) {
    number /= 1024;
    index += 1;
  }
  const digits = number >= 10 || index === 0 ? 0 : 1;
  return `${number.toFixed(digits)} ${units[index]}`;
}

export function formatDuration(value) {
  const total = Number(value);
  if (!Number.isFinite(total) || total <= 0) return "";
  const seconds = Math.round(total);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
  }
  return `${minutes}:${String(rest).padStart(2, "0")}`;
}

export function formatWait(value) {
  const total = Number(value);
  if (!Number.isFinite(total) || total < 0) return "";
  if (total < 1) return "menos de 1 s";
  if (total < 60) return `${Math.ceil(total)} s`;
  const minutes = Math.ceil(total / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest > 0 ? `${hours} h ${rest} min` : `${hours} h`;
}

export function statusLabel(status) {
  return (
    {
      queued: "En cola",
      running: "En curso",
      scheduled: "Programado",
      done: "Completado",
      error: "Error",
      cancelled: "Cancelado",
      interrupted: "Interrumpido",
    }[status] || status
  );
}

export function formatScheduled(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) return "";
  return new Date(number * 1000).toLocaleString("es-ES", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function formatDate(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value || "";
  return date.toLocaleString("es-ES", { dateStyle: "medium", timeStyle: "short" });
}

export function textSpan(text, className) {
  const span = document.createElement("span");
  if (className) span.className = className;
  span.textContent = text;
  return span;
}

export function normalizeTag(value) {
  return String(value || "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 40);
}

export function splitTags(value) {
  return String(value || "")
    .split(/[,;\n]+/)
    .map(normalizeTag)
    .filter(Boolean);
}

export function uniqueTags(values) {
  const seen = new Set();
  const result = [];
  for (const value of values) {
    const tag = normalizeTag(value);
    const key = tag.toLocaleLowerCase("es");
    if (!tag || seen.has(key)) continue;
    seen.add(key);
    result.push(tag);
    if (result.length >= MAX_TAGS) break;
  }
  return result;
}

export function tagsToText(tags) {
  return Array.isArray(tags) ? tags.join(", ") : "";
}

export function hasTag(tags, tag) {
  const key = String(tag || "").toLocaleLowerCase("es");
  return [...tags].some((item) => String(item).toLocaleLowerCase("es") === key);
}

export function supportsEmbed(path) {
  return /\.(mp4|m4a|m4v)$/i.test(String(path || ""));
}

export function fileName(path) {
  const text = String(path || "");
  const parts = text.split(/[\\/]/);
  return parts[parts.length - 1] || text;
}

export function extractUrl(text) {
  const match = String(text || "").match(/https?:\/\/[^\s]+/i);
  return match ? match[0] : "";
}
