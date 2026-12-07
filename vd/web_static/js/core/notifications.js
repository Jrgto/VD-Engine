/**
 * Preferencias de notificación, sonido y seguimiento de trabajos terminados.
 */

import {
  BASE_TITLE,
  NOTIFY_KEY,
  NOTIFY_SOUND_KEY,
  PENDING_STATES,
  TERMINAL_STATES,
  state,
} from "../state.js";
import { statusLabel } from "../utils.js";
import { $ } from "./dom.js";
import { requestTab } from "./events.js";
import { toast } from "./toasts.js";

let notificationAudio = null;

function storedFlag(key) {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function storeFlag(key, value) {
  try {
    localStorage.setItem(key, value ? "1" : "0");
  } catch {
    // Sin almacenamiento disponible: la preferencia dura esta visita.
  }
}

function notificationsSupported() {
  return typeof window.Notification === "function";
}

export function loadNotificationPrefs() {
  const notify = $("notify-jobs");
  const sound = $("notify-sound");
  const supported = notificationsSupported();
  const permitted =
    supported && window.Notification.permission === "granted" && storedFlag(NOTIFY_KEY);
  state.notifications.enabled = permitted;
  state.notifications.sound = storedFlag(NOTIFY_SOUND_KEY);
  if (notify) {
    notify.checked = permitted;
    notify.disabled = !supported;
    if (!supported) notify.title = "Tu navegador no admite notificaciones.";
  }
  if (sound) {
    sound.checked = state.notifications.sound;
    sound.disabled = !state.notifications.enabled;
  }
}

export async function toggleNotifications(event) {
  const notify = event.target;
  if (notify.checked && notificationsSupported()) {
    if (window.Notification.permission === "default") {
      try {
        const permission = await window.Notification.requestPermission();
        if (permission !== "granted") {
          notify.checked = false;
          toast("El navegador no concedió permiso para las notificaciones.", "warning");
          return;
        }
      } catch (error) {
        notify.checked = false;
        toast(`No se pudo pedir permiso: ${error.message}`, "warning");
        return;
      }
    } else if (window.Notification.permission !== "granted") {
      notify.checked = false;
      toast("Las notificaciones están bloqueadas para este sitio.", "warning");
      return;
    }
  }
  state.notifications.enabled = notify.checked;
  $("notify-sound").disabled = !state.notifications.enabled;
  storeFlag(NOTIFY_KEY, state.notifications.enabled);
  if (state.notifications.enabled && state.notifications.sound) {
    playNotificationSound();
  }
}

export function toggleNotificationSound(event) {
  state.notifications.sound = event.target.checked;
  storeFlag(NOTIFY_SOUND_KEY, state.notifications.sound);
  if (state.notifications.sound) playNotificationSound();
}

export function playNotificationSound() {
  try {
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtor) return;
    notificationAudio = notificationAudio || new AudioCtor();
    if (notificationAudio.state === "suspended") {
      notificationAudio.resume().catch(() => {});
    }
    const now = notificationAudio.currentTime;
    const oscillator = notificationAudio.createOscillator();
    const gain = notificationAudio.createGain();
    oscillator.type = "sine";
    oscillator.frequency.setValueAtTime(880, now);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(0.12, now + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.28);
    oscillator.connect(gain);
    gain.connect(notificationAudio.destination);
    oscillator.start(now);
    oscillator.stop(now + 0.3);
  } catch {
    // El sonido es opcional: si el navegador lo bloquea, no pasa nada.
  }
}

function announceJob(job) {
  if (!state.notifications.enabled) return;
  if (state.notifications.sound) playNotificationSound();
  if (!notificationsSupported() || window.Notification.permission !== "granted") {
    return;
  }
  const kind = job.kind === "download" ? "Descarga" : "Conversión";
  const outcome =
    job.status === "done"
      ? "completada"
      : job.status === "error"
        ? "con error"
        : job.status === "cancelled"
          ? "cancelada"
          : "interrumpida";
  const body =
    job.message ||
    (job.status === "done"
      ? "El trabajo terminó correctamente."
      : statusLabel(job.status));
  try {
    const notification = new window.Notification(`${kind} ${outcome}`, {
      body,
      tag: `vd-${job.id}`,
      silent: true,
    });
    notification.onclick = () => {
      window.focus();
      if (job.kind === "download" || job.kind === "convert") requestTab(job.kind);
      notification.close();
    };
  } catch {
    // Algunos navegadores exigen permiso explícito incluso tras concederlo.
  }
}

export function trackFinishedJobs() {
  const previous = state.notifications.previous;
  const current = new Set();
  for (const job of state.jobs) {
    current.add(job.id);
    const before = previous.get(job.id);
    if (
      before &&
      PENDING_STATES.has(before) &&
      TERMINAL_STATES.has(job.status) &&
      job.status !== "cancelled"
    ) {
      announceJob(job);
    }
    previous.set(job.id, job.status);
  }
  for (const id of [...previous.keys()]) {
    if (!current.has(id)) previous.delete(id);
  }
}

export function updateTitleBadge() {
  const pending = state.jobs.filter((job) => PENDING_STATES.has(job.status)).length;
  document.title = pending > 0 ? `(${pending}) ${BASE_TITLE}` : BASE_TITLE;
}
