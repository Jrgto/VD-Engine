/**
 * Trabajos en segundo plano: tarjetas de progreso, listado, polling y acciones
 * de cancelar, reintentar, reanudar o eliminar.
 */

import { api } from "./api.js";
import { loadConversions, loadDownloadHistory } from "./history.js";
import {
  ACTIVE_STATES,
  CANCELABLE_STATES,
  PENDING_STATES,
  TERMINAL_STATES,
  clearTrackedJob,
  setJobs,
  setTrackedJob,
  state,
} from "./state.js";
import {
  $,
  openDialog,
  requestTab,
  toast,
  trackFinishedJobs,
  updateTitleBadge,
} from "./ui.js";
import { formatScheduled, formatWait, statusLabel } from "./utils.js";

export function startJobCard(prefix) {
  $(`${prefix}-job`).hidden = false;
  $(`${prefix}-log`).textContent = "";
  $(`${prefix}-log-details`).open = false;
  const final = $(`${prefix}-final`);
  final.hidden = true;
  delete final.dataset.jobId;
  $(`${prefix}-final-message`).textContent = "";
  $(`${prefix}-bar`).style.width = "0%";
  const status = $(`${prefix}-status`);
  status.textContent = "En cola";
  status.dataset.status = "queued";
  $(`${prefix}-message`).textContent = "";
  $(`${prefix}-cancel`).hidden = false;
}

const ERROR_HINTS = [
  {
    pattern: /cookie|iniciar sesión|sign in|login|autenticaci/i,
    text: "Faltan cookies o la sesión ha caducado",
  },
  {
    pattern: /format|formato|no video formats|requested format/i,
    text: "Formato no disponible",
  },
  {
    pattern: /connection|timed out|timeout|network|dns|unreachable|conexión/i,
    text: "Error de conexión",
  },
  {
    pattern: /404|not found|no disponible|unavailable|private|privado/i,
    text: "El video no está disponible",
  },
  {
    pattern: /permission|permiso|access denied|denegado/i,
    text: "No hay permisos para acceder al archivo",
  },
];

export function friendlyJobMessage(job) {
  if (job.status === "done") {
    return job.kind === "convert" ? "Conversión exitosa" : "Descarga exitosa";
  }
  if (job.status === "cancelled") return "Cancelado";
  if (job.status === "interrupted") return "Interrumpido";
  if (job.status === "error") {
    const log = Array.isArray(job.log) ? job.log.slice(-8) : [];
    const sample = [job.message || "", ...log].join("\n");
    for (const hint of ERROR_HINTS) {
      if (hint.pattern.test(sample)) return hint.text;
    }
    return job.kind === "convert"
      ? "No se pudo convertir el archivo"
      : "No se pudo descargar el video";
  }
  return job.message || statusLabel(job.status);
}

export function showDuplicate(error, kind) {
  setTrackedJob(kind, error.jobId);
  startJobCard(kind);
  refreshJobs();
  toast(error.message, "warning", {
    label: "Ver trabajo",
    onClick: () => focusJob(kind),
  });
}

export function focusJob(kind) {
  requestTab(kind);
  const card = $(`${kind}-job`);
  card.hidden = false;
  card.scrollIntoView({ behavior: "smooth", block: "center" });
}

export function renderJobCard(prefix, job) {
  if (!job) return;
  const card = $(`${prefix}-job`);
  card.hidden = false;
  const status = $(`${prefix}-status`);
  let label = statusLabel(job.status);
  if (job.status === "queued" && job.queue_position) {
    label = `${label} · posición ${job.queue_position}`;
  } else if (job.status === "scheduled") {
    const when = formatScheduled(job.scheduled_at);
    if (when) label = `${label} · ${when}`;
  }
  status.textContent = label;
  status.dataset.status = job.status;

  const details = [];
  if (job.message) details.push(job.message);
  if (job.status === "queued" && job.estimated_wait != null) {
    details.push(`Espera estimada: ${formatWait(job.estimated_wait)}`);
  } else if (job.status === "running" && job.estimated_wait != null) {
    details.push(`Quedan ~${formatWait(job.estimated_wait)}`);
  } else if (job.status === "scheduled") {
    const when = formatScheduled(job.scheduled_at);
    if (when) details.push(`Se iniciará el ${when}`);
  }
  $(`${prefix}-message`).textContent = details.join(" · ");

  const progress = job.progress == null ? 0 : job.progress;
  $(`${prefix}-bar`).style.width = `${Math.max(0, Math.min(100, progress))}%`;
  const log = $(`${prefix}-log`);
  log.textContent = (job.log || []).slice(-150).join("\n");
  const final = $(`${prefix}-final`);
  const finalMessage = $(`${prefix}-final-message`);
  const logDetails = $(`${prefix}-log-details`);
  const finished = TERMINAL_STATES.has(job.status);
  final.hidden = !finished;
  if (finished) {
    finalMessage.textContent = friendlyJobMessage(job);
    finalMessage.dataset.status = job.status;
    finalMessage.title = job.message || "";
    if (final.dataset.jobId !== job.id) {
      final.dataset.jobId = job.id;
      logDetails.open = false;
    }
    logDetails.hidden = !(job.log && job.log.length);
  } else {
    logDetails.open = false;
    logDetails.hidden = false;
    delete final.dataset.jobId;
  }
  log.scrollTop = log.scrollHeight;
  $(`${prefix}-cancel`).hidden = !CANCELABLE_STATES.has(job.status);
}

function resultFolder(job) {
  if (job.output_dir) return String(job.output_dir);
  const path = String(job.result_path || "");
  const folder = path.replace(/[\\/][^\\/]+$/, "");
  return folder && folder !== path ? folder : "";
}

async function openJobResult(job, kind) {
  try {
    await api(`/api/jobs/${job.id}/open`, { method: "POST", body: { kind } });
    toast(kind === "folder" ? "Carpeta abierta." : "Archivo abierto.", "success");
  } catch (error) {
    toast(error.message);
  }
}

export function renderHistory() {
  const list = $("history-list");
  list.textContent = "";
  if (state.jobs.length === 0) {
    const item = document.createElement("li");
    item.className = "muted";
    item.textContent = "Sin trabajos todavía.";
    list.append(item);
    return;
  }
  for (const job of state.jobs) {
    const item = document.createElement("li");
    item.className = "history-item";

    const info = document.createElement("div");
    info.className = "history-info";
    const kind = document.createElement("span");
    kind.className = "badge";
    kind.textContent = job.kind;
    const status = document.createElement("span");
    status.className = `status status-${job.status}`;
    status.textContent = statusLabel(job.status);
    const message = document.createElement("span");
    message.className = "history-message";
    const details = [];
    if (job.message) details.push(job.message);
    if (job.status === "queued" && job.queue_position) {
      details.push(`posición ${job.queue_position}`);
    }
    if (ACTIVE_STATES.has(job.status) && job.estimated_wait != null) {
      details.push(`espera ~${formatWait(job.estimated_wait)}`);
    }
    if (job.status === "scheduled") {
      const when = formatScheduled(job.scheduled_at);
      if (when) details.push(`programado para ${when}`);
    }
    message.textContent = details.join(" · ");
    info.append(kind, status, message);

    const actions = document.createElement("div");
    actions.className = "download-actions";
    if (CANCELABLE_STATES.has(job.status)) {
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "link danger";
      cancel.textContent = "Cancelar";
      cancel.addEventListener("click", () => cancelJobById(job));
      actions.append(cancel);
    }
    if (job.retryable) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "link";
      retry.textContent = "Reintentar";
      retry.addEventListener("click", () => retryJob(job));
      actions.append(retry);
    }
    if (job.status === "done" && job.result_path) {
      const openFile = document.createElement("button");
      openFile.type = "button";
      openFile.className = "link";
      openFile.textContent = "Abrir archivo";
      openFile.title = "Abrir el archivo generado por este trabajo";
      openFile.addEventListener("click", () => openJobResult(job, "file"));
      actions.append(openFile);
      const folder = resultFolder(job);
      if (folder) {
        const openFolder = document.createElement("button");
        openFolder.type = "button";
        openFolder.className = "link";
        openFolder.textContent = "Abrir carpeta";
        openFolder.title = "Abrir la carpeta donde está el archivo";
        openFolder.addEventListener("click", () => openJobResult(job, "folder"));
        actions.append(openFolder);
      }
    }
    if (TERMINAL_STATES.has(job.status)) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "link danger";
      remove.textContent = "Quitar";
      remove.addEventListener("click", () => deleteJob(job));
      actions.append(remove);
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "link";
    button.textContent = "Ver registro";
    button.addEventListener("click", () => showHistory(job));
    actions.append(button);

    item.append(info, actions);
    list.append(item);
  }
}

export function showHistory(job) {
  $("history-title").textContent = `${job.kind} · ${statusLabel(job.status)}`;
  $("history-log").textContent = (job.log || []).join("\n") || "Sin salida.";
  openDialog($("history-dialog"));
}

export function startPolling() {
  if (state.polling) return;
  state.polling = window.setInterval(refreshJobs, 1500);
}

export function stopPolling() {
  if (!state.polling) return;
  window.clearInterval(state.polling);
  state.polling = null;
}

export async function retryJob(job) {
  try {
    const data = await api(`/api/jobs/${job.id}/retry`, { method: "POST" });
    if (job.kind === "download" || job.kind === "convert") {
      setTrackedJob(job.kind, data.id);
      startJobCard(job.kind);
    }
    await refreshJobs();
    toast("Trabajo reintentado.", "success");
  } catch (error) {
    if (
      error.status === 409 &&
      error.jobId &&
      (job.kind === "download" || job.kind === "convert")
    ) {
      showDuplicate(error, job.kind);
    } else {
      toast(error.message);
    }
  }
}

export async function deleteJob(job) {
  try {
    await api(`/api/jobs/${job.id}`, { method: "DELETE" });
    for (const kind of ["download", "convert"]) {
      if (state.tracked[kind] === job.id) {
        clearTrackedJob(kind);
        $(`${kind}-job`).hidden = true;
      }
    }
    await refreshJobs();
    toast("Trabajo eliminado.", "success");
  } catch (error) {
    toast(error.message);
  }
}

export async function resumeInterruptedJobs() {
  try {
    const data = await api("/api/jobs/resume", { method: "POST" });
    const resumed = Number(data.resumed) || 0;
    const skipped = Array.isArray(data.skipped) ? data.skipped.length : 0;
    if (resumed === 0) {
      toast(
        skipped > 0
          ? "No se pudo reanudar: ya hay trabajos idénticos en cola."
          : "No hay trabajos interrumpidos.",
        skipped > 0 ? "warning" : "success"
      );
    } else {
      let message = `${resumed} trabajo(s) reanudado(s).`;
      if (skipped > 0) message += ` ${skipped} omitido(s).`;
      toast(message, "success");
    }
    await refreshJobs();
  } catch (error) {
    toast(error.message);
  }
}

export async function clearFinishedJobs() {
  if (
    !window.confirm(
      "¿Vaciar los trabajos terminados? No se borran archivos ni el historial."
    )
  ) {
    return;
  }
  try {
    const data = await api("/api/jobs", { method: "DELETE" });
    for (const kind of ["download", "convert"]) {
      const id = state.tracked[kind];
      const job = state.jobs.find((item) => item.id === id);
      if (job && TERMINAL_STATES.has(job.status)) {
        clearTrackedJob(kind);
        $(`${kind}-job`).hidden = true;
      }
    }
    await refreshJobs();
    toast(`${data.deleted} trabajo(s) eliminado(s).`, "success");
  } catch (error) {
    toast(error.message);
  }
}

export async function refreshJobs() {
  try {
    const data = await api("/api/jobs");
    setJobs(data.jobs);
    const byId = new Map(state.jobs.map((job) => [job.id, job]));
    for (const kind of ["download", "convert"]) {
      const id = state.tracked[kind];
      if (!id) continue;
      const job = byId.get(id);
      if (!job) continue;
      renderJobCard(kind, job);
      if (job.status === "done" && !state.doneJobs.has(id)) {
        state.doneJobs.add(id);
        if (kind === "download") loadDownloadHistory();
        else loadConversions();
      }
    }
    renderHistory();
    const interrupted = state.jobs.filter((job) => job.status === "interrupted").length;
    const resume = $("jobs-resume");
    if (resume) {
      resume.hidden = interrupted === 0;
      resume.textContent =
        interrupted === 1
          ? "Reanudar interrumpido (1)"
          : `Reanudar interrumpidos (${interrupted})`;
    }
    trackFinishedJobs();
    updateTitleBadge();
    state.hasActiveJobs = state.jobs.some((job) => ACTIVE_STATES.has(job.status));
    const hasPending = state.jobs.some((job) => PENDING_STATES.has(job.status));
    if (hasPending) {
      startPolling();
    } else {
      stopPolling();
    }
  } catch (error) {
    stopPolling();
    toast(error.message);
  }
}

export async function cancelJobId(id) {
  if (!id) return;
  try {
    await api(`/api/jobs/${id}/cancel`, { method: "POST" });
    await refreshJobs();
  } catch (error) {
    toast(error.message);
  }
}

export async function cancelJob(kind) {
  await cancelJobId(state.tracked[kind]);
}

export async function cancelJobById(job) {
  await cancelJobId(job.id);
}
