/**
 * Cliente HTTP de la interfaz.
 *
 * Centraliza las llamadas al backend: serializa el cuerpo, interpreta la
 * respuesta y lanza errores con `status` y `jobId` cuando el servidor falla.
 */

export async function api(path, { method = "GET", body } = {}) {
  const options = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!response.ok) {
    const detail = (data && (data.detail || data.error)) || response.statusText || "Error";
    const error = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    error.status = response.status;
    error.jobId = data && typeof data === "object" ? data.job_id || null : null;
    throw error;
  }
  return data;
}
