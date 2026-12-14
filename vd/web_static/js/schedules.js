/**
 * Programaciones recurrentes: formulario, listado, edición e historial de
 * ejecuciones.
 */

import { api } from "./api.js";
import {
  applyConvertSettingsToForm,
  batchMode,
  convertConfiguration,
} from "./converter.js";
import {
  applyDownloadSettingsToForm,
  collectDownloadSettings,
  openDownloadAdvanced,
  playlistSelection,
  setDownloadUrl,
} from "./downloads.js";
import { refreshJobs } from "./jobs.js";
import { WEEKDAY_NAMES, state } from "./state.js";
import {
  $,
  closeDialog,
  openDialog,
  requestTab,
  setBusy,
  toast,
} from "./ui.js";
import { fileName, formatScheduled, textSpan } from "./utils.js";

export function scheduleRecurrenceFields() {
  const recurrence = $("schedule-recurrence").value;
  $("schedule-interval-field").hidden = recurrence !== "interval";
  $("schedule-time-field").hidden = recurrence === "interval";
  $("schedule-weekdays-field").hidden = recurrence !== "weekly";
}

export function currentDownloadScheduleSettings() {
  const url = $("url").value.trim();
  if (!url) {
    toast("Escribe una URL antes de programar.");
    return null;
  }
  let playlist = playlistSelection();
  if (!playlist) return null;
  const draft = state.scheduleDraft;
  if (draft && draft.editId && !state.probe.playlist) {
    playlist = {
      playlist: draft.settings.playlist || "single",
      playlist_items: draft.settings.playlist_items || [],
    };
  }
  return {
    url,
    ...collectDownloadSettings(),
    playlist: playlist.playlist,
    playlist_items: playlist.playlist_items,
  };
}

export function currentConvertScheduleSettings() {
  if (batchMode()) {
    toast("Las programaciones son solo para conversiones individuales.");
    return null;
  }
  const path = $("convert-path").value.trim();
  if (!path) {
    toast("Indica el archivo que quieres convertir.");
    return null;
  }
  const settings = convertConfiguration();
  if (!settings) {
    toast("Indica un inicio y un fin válidos.");
    return null;
  }
  settings.path = path;
  return settings;
}

export function fillScheduleForm(schedule) {
  $("schedule-name").value = schedule.name || "";
  $("schedule-recurrence").value = schedule.recurrence || "daily";
  $("schedule-interval").value = schedule.interval_minutes || 60;
  $("schedule-time").value = schedule.time_of_day || "03:00";
  $("schedule-missed").value = schedule.missed_policy || "catch_up_once";
  $("schedule-enabled").checked = schedule.enabled !== false;
  const days = new Set((schedule.weekdays || []).map(Number));
  document.querySelectorAll("#schedule-weekdays input").forEach((input) => {
    input.checked = days.has(Number(input.value));
  });
  scheduleRecurrenceFields();
}

export function openScheduleDialog(kind) {
  const settings =
    kind === "download"
      ? currentDownloadScheduleSettings()
      : currentConvertScheduleSettings();
  if (!settings) return;
  state.scheduleDraft = { kind, settings };
  $("schedule-dialog-title").textContent = "Programar recurrente";
  $("schedule-save").textContent = "Guardar programación";
  $("schedule-summary").textContent =
    kind === "download"
      ? `Descarga: ${settings.url}`
      : `Conversión: ${fileName(settings.path)}`;
  fillScheduleForm({
    name:
      kind === "download"
        ? `Descarga ${new Date().toLocaleDateString("es-ES")}`
        : `Conversión ${fileName(settings.path)}`,
    recurrence: "daily",
    interval_minutes: 60,
    time_of_day: "03:00",
    missed_policy: "catch_up_once",
    enabled: true,
    weekdays: [],
  });
  openDialog($("schedule-dialog"));
}

export async function startEditSchedule(id) {
  try {
    const data = await api(`/api/schedules/${id}`);
    const schedule = data.schedule;
    const settings = schedule.settings || {};
    if (schedule.kind === "download") {
      setDownloadUrl(settings.url || "");
      state.probe.playlist = null;
      state.probe.selectedItems.clear();
      applyDownloadSettingsToForm(settings);
      openDownloadAdvanced();
      requestTab("download");
    } else {
      applyConvertSettingsToForm(settings);
      requestTab("convert");
    }
    state.scheduleDraft = { kind: schedule.kind, settings, editId: schedule.id };
    $("schedule-dialog-title").textContent = "Editar programación";
    $("schedule-save").textContent = "Guardar cambios";
    $("schedule-summary").textContent =
      schedule.kind === "download"
        ? `Descarga: ${settings.url || ""}`
        : `Conversión: ${fileName(settings.path || "")}`;
    fillScheduleForm(schedule);
    openDialog($("schedule-dialog"));
  } catch (error) {
    toast(error.message);
  }
}

export async function duplicateSchedule(id) {
  try {
    await api(`/api/schedules/${id}/duplicate`, { method: "POST", body: {} });
    toast("Programación duplicada.", "success");
    await loadSchedules();
  } catch (error) {
    toast(error.message);
  }
}

export async function showScheduleRuns(id) {
  try {
    const data = await api(`/api/schedules/${id}`);
    const schedule = data.schedule;
    $("schedule-runs-title").textContent = `Historial: ${schedule.name}`;
    const upcoming = Array.isArray(data.upcoming) ? data.upcoming : [];
    $("schedule-runs-upcoming").textContent = upcoming.length
      ? `Próximas ejecuciones: ${upcoming.map((value) => formatScheduled(value)).join(" · ")}`
      : "No hay próximas ejecuciones.";
    const list = $("schedule-runs-list");
    list.textContent = "";
    const runs = Array.isArray(data.runs) ? data.runs : [];
    if (runs.length === 0) {
      const empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = "Sin ejecuciones registradas.";
      list.append(empty);
    }
    for (const run of runs) {
      const item = document.createElement("li");
      item.className = "download-item";
      const main = document.createElement("div");
      main.className = "download-main";
      const titleRow = document.createElement("div");
      titleRow.className = "download-title-row";
      titleRow.append(textSpan(formatScheduled(run.ran_at), "download-title"));
      titleRow.append(textSpan(scheduleStatusLabel(run.status), "badge"));
      main.append(titleRow);
      const meta = document.createElement("div");
      meta.className = "download-meta";
      if (run.action) meta.append(textSpan(`Acción: ${run.action}`));
      if (run.job_id) meta.append(textSpan(`Trabajo: ${run.job_id}`));
      if (run.next_run_at) {
        meta.append(textSpan(`Siguiente: ${formatScheduled(run.next_run_at)}`));
      }
      main.append(meta);
      if (run.detail) main.append(textSpan(run.detail, "muted"));
      item.append(main);
      list.append(item);
    }
    openDialog($("schedule-runs-dialog"));
  } catch (error) {
    toast(error.message);
  }
}

export function scheduleRecurrenceLabel(schedule) {
  if (schedule.recurrence === "interval") {
    const minutes = Number(schedule.interval_minutes) || 0;
    if (minutes % 1440 === 0) return `Cada ${minutes / 1440} día(s)`;
    if (minutes % 60 === 0) return `Cada ${minutes / 60} hora(s)`;
    return `Cada ${minutes} min`;
  }
  const time = schedule.time_of_day || "";
  if (schedule.recurrence === "weekly") {
    const days = (schedule.weekdays || [])
      .map((day) => WEEKDAY_NAMES[day] || "")
      .filter(Boolean)
      .join(", ");
    return `Semanal: ${days} a las ${time}`;
  }
  return `Diaria a las ${time}`;
}

export function scheduleStatusLabel(status) {
  return (
    {
      queued: "En cola",
      running: "En curso",
      scheduled: "Programado",
      done: "Completado",
      error: "Error",
      cancelled: "Cancelado",
      interrupted: "Interrumpido",
      skipped: "Omitida",
      overlap: "Omitida (trabajo activo)",
      missing: "Trabajo no encontrado",
    }[status] || status || "Sin ejecuciones"
  );
}

export function scheduleSummary(schedule) {
  const settings = schedule.settings || {};
  if (schedule.kind === "convert") {
    return fileName(settings.path) || "Conversión";
  }
  const url = settings.url || "";
  if (settings.playlist === "all") return `${url} (lista completa)`;
  if (settings.playlist === "items") {
    return `${url} (${(settings.playlist_items || []).length} entradas)`;
  }
  return url;
}

export function renderSchedules() {
  const list = $("schedules-list");
  list.textContent = "";
  if (state.schedules.length === 0) {
    const empty = document.createElement("li");
    empty.className = "muted";
    empty.textContent = "Sin programaciones todavía.";
    list.append(empty);
    return;
  }
  for (const schedule of state.schedules) {
    const item = document.createElement("li");
    item.className = "download-item schedule-item";

    const main = document.createElement("div");
    main.className = "download-main";
    const titleRow = document.createElement("div");
    titleRow.className = "download-title-row";
    titleRow.append(textSpan(schedule.name, "download-title"));
    if (!schedule.enabled) {
      titleRow.append(textSpan("Pausada", "badge"));
    }
    main.append(titleRow);

    const meta = document.createElement("div");
    meta.className = "download-meta";
    meta.append(textSpan(schedule.kind === "download" ? "Descarga" : "Conversión"));
    meta.append(textSpan(scheduleRecurrenceLabel(schedule)));
    if (schedule.next_run_at) {
      meta.append(textSpan(`Próxima: ${formatScheduled(schedule.next_run_at)}`));
    }
    if (schedule.last_status) {
      meta.append(textSpan(`Última: ${scheduleStatusLabel(schedule.last_status)}`));
    }
    main.append(meta);

    main.append(textSpan(scheduleSummary(schedule), "muted schedule-summary"));

    const actions = document.createElement("div");
    actions.className = "download-actions";
    const runButton = document.createElement("button");
    runButton.type = "button";
    runButton.className = "secondary small";
    runButton.textContent = "Ejecutar ahora";
    runButton.addEventListener("click", () => runScheduleNow(schedule.id));
    const editButton = document.createElement("button");
    editButton.type = "button";
    editButton.className = "secondary small";
    editButton.textContent = "Editar";
    editButton.addEventListener("click", () => startEditSchedule(schedule.id));
    const duplicateButton = document.createElement("button");
    duplicateButton.type = "button";
    duplicateButton.className = "secondary small";
    duplicateButton.textContent = "Duplicar";
    duplicateButton.addEventListener("click", () => duplicateSchedule(schedule.id));
    const historyButton = document.createElement("button");
    historyButton.type = "button";
    historyButton.className = "secondary small";
    historyButton.textContent = "Historial";
    historyButton.addEventListener("click", () => showScheduleRuns(schedule.id));
    const toggleButton = document.createElement("button");
    toggleButton.type = "button";
    toggleButton.className = "secondary small";
    toggleButton.textContent = schedule.enabled ? "Pausar" : "Reanudar";
    toggleButton.addEventListener("click", () =>
      toggleSchedule(schedule.id, !schedule.enabled)
    );
    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "link danger";
    deleteButton.textContent = "Borrar";
    deleteButton.addEventListener("click", () =>
      deleteSchedule(schedule.id, schedule.name)
    );
    actions.append(
      runButton,
      editButton,
      duplicateButton,
      historyButton,
      toggleButton,
      deleteButton
    );
    main.append(actions);

    item.append(main);
    list.append(item);
  }
}

export async function loadSchedules() {
  try {
    const data = await api("/api/schedules");
    state.schedules = Array.isArray(data.schedules) ? data.schedules : [];
    renderSchedules();
  } catch (error) {
    toast(error.message);
  }
}

export async function saveSchedule(event) {
  event.preventDefault();
  const draft = state.scheduleDraft;
  if (!draft) return;
  const recurrence = $("schedule-recurrence").value;
  const name = $("schedule-name").value.trim();
  if (!name) {
    toast("Escribe un nombre para la programación.");
    return;
  }
  const weekdays = [
    ...document.querySelectorAll("#schedule-weekdays input:checked"),
  ].map((input) => Number(input.value));
  if (recurrence === "weekly" && weekdays.length === 0) {
    toast("Selecciona al menos un día de la semana.");
    return;
  }
  const settings =
    draft.kind === "download"
      ? currentDownloadScheduleSettings()
      : currentConvertScheduleSettings();
  if (!settings) return;
  const body = {
    name,
    settings,
    recurrence,
    interval_minutes:
      recurrence === "interval" ? Number($("schedule-interval").value) : null,
    time_of_day: recurrence === "interval" ? null : $("schedule-time").value,
    weekdays: recurrence === "weekly" ? weekdays : [],
    missed_policy: $("schedule-missed").value,
    enabled: $("schedule-enabled").checked,
  };
  const editing = Boolean(draft.editId);
  const saveLabel = editing ? "Guardar cambios" : "Guardar programación";
  setBusy($("schedule-save"), true, "Guardando…");
  try {
    if (editing) {
      await api(`/api/schedules/${draft.editId}`, { method: "PATCH", body });
    } else {
      await api("/api/schedules", {
        method: "POST",
        body: { ...body, kind: draft.kind },
      });
    }
    closeDialog($("schedule-dialog"));
    state.scheduleDraft = null;
    toast(editing ? "Programación actualizada." : "Programación guardada.", "success");
    requestTab("schedules");
    await loadSchedules();
  } catch (error) {
    toast(error.message, error.status === 400 ? "warning" : "error");
  } finally {
    setBusy($("schedule-save"), false, saveLabel);
  }
}

export async function toggleSchedule(id, enabled) {
  try {
    await api(`/api/schedules/${id}`, { method: "PATCH", body: { enabled } });
    await loadSchedules();
  } catch (error) {
    toast(error.message);
  }
}

export async function deleteSchedule(id, name) {
  if (!window.confirm(`¿Borrar la programación «${name}»?`)) return;
  try {
    await api(`/api/schedules/${id}`, { method: "DELETE" });
    toast("Programación borrada.", "success");
    await loadSchedules();
  } catch (error) {
    toast(error.message);
  }
}

export async function runScheduleNow(id) {
  try {
    await api(`/api/schedules/${id}/run`, { method: "POST" });
    toast("Programación lanzada.", "success");
    await loadSchedules();
    await refreshJobs();
  } catch (error) {
    toast(error.message, error.status === 409 ? "warning" : "error");
  }
}
