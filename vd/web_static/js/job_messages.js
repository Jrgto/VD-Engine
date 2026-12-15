/**
 * Mensajes finales de los trabajos y heurísticas de error.
 *
 * Módulo puro (sin DOM ni estado) para poder probar la clasificación de
 * errores de forma aislada.
 */

const ERROR_HINTS = [
  {
    // Debe ir antes que las cookies: yt-dlp incluye la URL redirigida
    // (por ejemplo login.php) dentro del propio «Unsupported URL».
    pattern: /unsupported url|unable to extract|no suitable extractor|url no soportada|url no reconocida/i,
    text: "URL no soportada o no reconocida por el descargador",
  },
  {
    // Solo señales explícitas de autenticación: ver «login» suelto en una
    // URL redirigida no basta para culpar a las cookies.
    pattern: /\bcookies?\b|login required|log in to|please log in|sign in to|inicia sesión|iniciar sesión|authentication required|http error 403|403 forbidden/i,
    text: "Faltan cookies o la sesión ha caducado",
  },
  {
    pattern: /\b404\b|not found|no encontrad[oa]/i,
    text: "No se encontró el contenido (404)",
  },
  {
    pattern: /http error 5\d\d|internal server error|bad gateway|service unavailable|gateway timeout/i,
    text: "El servidor del sitio falló. Inténtalo más tarde",
  },
  {
    pattern: /connection|timed out|timeout|network|dns|unreachable|connection reset|ssl|conexión/i,
    text: "Error de conexión",
  },
  {
    pattern: /format|formato|no video formats|requested format/i,
    text: "Formato no disponible",
  },
  {
    pattern:
      /video unavailable|no longer available|private video|privado|removed by|not available in your country/i,
    text: "El video no está disponible",
  },
  {
    pattern: /permission|permiso|access denied|denegado|forbidden/i,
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
  return job.message || "";
}
