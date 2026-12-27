/**
 * Estado compartido de la interfaz.
 *
 * Se exporta un único objeto mutable para que todos los módulos trabajen sobre
 * la misma instancia, junto con constantes y pequeñas funciones de actualización.
 */

export const ACTIVE_STATES = new Set(["queued", "running"]);
export const PENDING_STATES = new Set(["queued", "running", "scheduled"]);
export const CANCELABLE_STATES = new Set(["queued", "running", "scheduled"]);
export const TERMINAL_STATES = new Set(["done", "error", "cancelled", "interrupted"]);

export const CONVERT_OPTIONS = {
  resolution: [
    ["1080", "1080p"],
    ["720", "720p"],
    ["480", "480p"],
    ["360", "360p"],
  ],
  format: [
    ["mkv", "MKV"],
    ["avi", "AVI"],
    ["webm", "WebM"],
    ["gif", "GIF"],
    ["mp4", "MP4"],
  ],
  audio: [
    ["mp3", "MP3"],
    ["ogg", "OGG"],
    ["wav", "WAV"],
    ["m4a", "M4A"],
  ],
  compress: [
    ["23", "Alta calidad (CRF 23)"],
    ["28", "Equilibrada (CRF 28)"],
    ["33", "Más comprimida (CRF 33)"],
  ],
  trim: [],
  info: [],
};

export const CONVERSION_LABELS = {
  resolution: "Resolución",
  format: "Formato",
  audio: "Audio",
  compress: "Comprimir",
  trim: "Recorte",
};

export const WEEKDAY_NAMES = [
  "lunes",
  "martes",
  "miércoles",
  "jueves",
  "viernes",
  "sábado",
  "domingo",
];

export const THEME_KEY = "vd-theme";
export const NOTIFY_KEY = "vd-notify";
export const NOTIFY_SOUND_KEY = "vd-notify-sound";
export const BASE_TITLE = document.title || "vd";

export const state = {
  config: null,
  subtitles: new Map(),
  jobs: [],
  tracked: { download: null, convert: null },
  doneJobs: new Set(),
  notifications: {
    enabled: false,
    sound: false,
    previous: new Map(),
  },
  polling: null,
  downloadTags: [],
  downloadUrlForOptions: "",
  probe: {
    title: "",
    size: null,
    formats: new Map(),
    pendingQuality: "",
    pendingSubtitles: [],
    playlist: null,
    selectedItems: new Set(),
    url: "",
    loading: false,
    requestId: 0,
  },
  presets: {
    download: [],
    convert: [],
  },
  convert: {
    tags: [],
    loadedPath: "",
    timer: null,
    requestId: 0,
  },
  history: {
    downloads: [],
    total: 0,
    tags: [],
    genres: [],
    selectedTags: new Set(),
    selected: new Set(),
    genre: "",
    sort: "recent",
    query: "",
    tagMode: "any",
    dateFrom: "",
    dateTo: "",
    minSize: "",
    maxSize: "",
    minRating: "",
  },
  conversions: {
    items: [],
    total: 0,
    query: "",
  },
  schedules: [],
  scheduleDraft: null,
  hasActiveJobs: false,
};

export function setJobs(jobs) {
  state.jobs = Array.isArray(jobs) ? jobs : [];
}

export function setTrackedJob(kind, id) {
  if (kind === "download" || kind === "convert") state.tracked[kind] = id;
}

export function clearTrackedJob(kind) {
  if (kind === "download" || kind === "convert") state.tracked[kind] = null;
}
